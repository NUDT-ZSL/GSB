import json
from pathlib import Path

import pytest

from swimret.components import compute_components
from swimret.generator import build_dataset
from swimret.normalize import normalize_document, normalize_file
from swimret.queryparse import parse_query_text
from swimret.weights import WeightError, compute_weights

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def accounts():
    clips_doc, queries_doc, truth_doc = build_dataset(20261207)
    report = normalize_document(clips_doc)
    records = report["records"]
    out = {}
    for entry in queries_doc["queries"]:
        parsed = parse_query_text(entry["raw_text"], query_id=entry["query_id"])
        if parsed["status"] != "ok":
            continue
        bundle = compute_components(records, parsed, seed=20261207, bootstrap_repeats=16)
        weights = compute_weights(bundle)
        out[entry["query_id"]] = (parsed, bundle, weights)
    return records, truth_doc, out


def test_direction_pairs(accounts):
    _records, truth, out = accounts
    for pair in truth["direction_pairs"]:
        qid = pair["query_id"]
        _parsed, bundle, _w = out[qid]
        matrix = bundle["scores_matrix"]
        field = pair["channel"]
        pos = matrix[field][bundle["clip_ids"].index(pair["positive_clip_id"])]
        neg = matrix[field][bundle["clip_ids"].index(pair["negative_clip_id"])]
        if pair["subfield"] == "turn":
            assert pos > neg
        else:
            assert pos - neg >= 0.15, (pair["pair_id"], pos, neg)


def test_missing_components_are_neutral_with_flag(accounts):
    _records, _truth, out = accounts
    _parsed, bundle, _w = out["Q01"]
    for index, clip_id in enumerate(bundle["clip_ids"]):
        if bundle["missing_matrix"]["split"][index]:
            assert bundle["scores_matrix"]["split"][index] == 0.5
            assert bundle["clip_components"][index]["missing"]["split"] is True


def test_weights_normalized_and_query_dependent(accounts):
    _records, _truth, out = accounts
    w1 = out["Q01"][2]["weight_map"]
    w13 = out["Q13"][2]["weight_map"]
    assert abs(sum(w1.values()) - 1.0) < 1e-9
    assert all(w >= 0 for w in w1.values())
    # Q13 只有计时槽位 -> 权重全部集中在 split
    assert w13["split"] == pytest.approx(1.0, abs=1e-9)
    assert w13["stroke"] == 0.0 and w13["cycle"] == 0.0
    # 每条权重都带覆盖度与方差两项来源
    for row in out["Q01"][2]["weights"]:
        assert "coverage" in row and "stability_variance" in row
        assert row["coverage_source"]["total_clips"] == 56


def test_E_WEIGHT_when_no_coverage():
    report = normalize_file(ROOT / "tests" / "fixtures" / "edge_no_coverage.json")
    assert report["status"] == "ok"
    parsed = parse_query_text("划频高于 50 次/分", query_id="EW")
    bundle = compute_components(report["records"], parsed, seed=1, bootstrap_repeats=8)
    with pytest.raises(WeightError) as exc:
        compute_weights(bundle)
    assert exc.value.envelope()["error"]["code"] == "E_WEIGHT"
