import json
from pathlib import Path

import pytest

from swimret.generator import build_dataset
from swimret.normalize import normalize_document, normalize_file

ROOT = Path(__file__).resolve().parents[1]


def test_generated_dataset_normalizes_clean():
    clips_doc, _, _ = build_dataset(20261207)
    report = normalize_document(clips_doc)
    assert report["status"] == "ok"
    assert report["error_count"] == 0
    assert report["clip_count"] == 56
    assert report["field_coverage"]["stroke"] == 56
    assert report["field_coverage"]["cycle"] == 56
    assert report["field_coverage"]["cadence"] < 56  # 刻意缺失
    assert report["field_coverage"]["turn"] < 56
    # 每条片段都有来源清单与转换痕迹
    for clip in report["clips"]:
        assert set(clip["sources"]) == {"stroke", "cycle", "split", "cadence", "turn"}
        assert clip["traces"], clip["clip_id"]


def test_missing_registered_as_null_not_zero():
    clips_doc, _, _ = build_dataset(20261207)
    report = normalize_document(clips_doc)
    missing_cadence = [r for r in report["records"] if r["cadence"] is None]
    assert missing_cadence
    for record in missing_cadence:
        assert "cadence" in record["missing_fields"]
        assert record["cadence"] is None
    missing_turn = [r for r in report["records"] if r["turn"] is None]
    assert missing_turn
    for record in missing_turn:
        assert "turn" in record["missing_fields"]
        assert record["turn"] is None


def test_bad_fixture_returns_E_FIELD_with_clip_and_field():
    report = normalize_file(ROOT / "tests" / "fixtures" / "bad_clips.json")
    assert report["status"] == "E_FIELD"
    by_clip_field = {(e["clip_id"], e["field"]): e for e in report["errors"]}
    assert ("BAD02", "stroke_label") in by_clip_field
    assert by_clip_field[("BAD02", "stroke_label")]["reason"] == "unrecognized_stroke_label"
    assert ("BAD03", "split_times") in by_clip_field
    assert by_clip_field[("BAD03", "split_times")]["reason"] == "negative_timing"
    # 合法片段仍被接受
    assert report["accepted_count"] == 1


def test_partial_split_intervals_preserved():
    clips_doc, _, _ = build_dataset(20261207)
    report = normalize_document(clips_doc)
    partial = [r for r in report["records"] if 0 < len(r["splits"]) < 3]
    assert partial  # 存在只测到部分区间的片段
    coverage = report["field_coverage"]["split_segments"]
    assert all(seg in coverage for seg in ("25m", "50m", "100m"))


def test_alias_traces_recorded():
    clips_doc, _, _ = build_dataset(20261207)
    report = normalize_document(clips_doc)
    stroke_traces = [t for c in report["clips"] for t in c["traces"] if t["field"] == "stroke"]
    assert any(t["to"] == "freestyle" and t["from"].lower() == "freestyle"
               for t in stroke_traces if t.get("from", "").lower() == "freestyle")
    assert any("FR" in str(t.get("raw_value")) for t in stroke_traces)
