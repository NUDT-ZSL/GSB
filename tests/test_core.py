"""Fast known-answer tests for parsing, conflicts, vectors, geometry anchors and incrementality."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from luthier_geom.acceptance import CHECK_NAMES
from luthier_geom.constraints import analyze_text, load_params
from luthier_geom.fixtures import (
    SPECIAL_UNKNOWN_EXPECTED, build_all_samples, load_descriptions,
    render_descriptions_bytes,
)
from luthier_geom.pipeline import evaluate_sample, generate_scheme, modify_scheme
from luthier_geom.textparse import Lexicon, parse_text
from luthier_geom.vectors import VECTOR_DIM, encode_vector


REPO = Path(__file__).resolve().parent.parent
SEED = 20261208


@pytest.fixture(scope="module")
def params():
    return load_params(REPO / "data" / "process_params.json")


@pytest.fixture(scope="module")
def payload():
    return load_descriptions(REPO / "data" / "descriptions.json")


def _sample(payload, sid):
    return next(s for s in payload["samples"] if s["id"] == sid)


@pytest.mark.parametrize("sid,expected", list(SPECIAL_UNKNOWN_EXPECTED.items()))
def test_special_unknowns(sid, expected, payload):
    parsed = parse_text(_sample(payload, sid)["text"], Lexicon())
    assert parsed["unknown_terms"] == expected


def test_p000_first_offset_and_rule_tuple(payload):
    parsed = parse_text(_sample(payload, "SMP-000-PROMPT")["text"], Lexicon())
    yun = [h for h in parsed["hits"] if h["rule_id"] == "KW-MAT-SPRUCE"][0]
    assert (yun["start_char"], yun["end_char"], yun["line"], yun["column"]) == (0, 2, 1, 1)
    rule_starts = [(h["rule_id"], h["start_char"]) for h in parsed["hits"] if h["category"] != "region"]
    assert ("KW-TIMBRE-RICH", 10) in rule_starts
    assert ("KW-TIMBRE-MIDTIGHT", 28) in rule_starts


def test_fixture_bytes_deterministic():
    assert render_descriptions_bytes(SEED) == render_descriptions_bytes(SEED)
    samples = build_all_samples(SEED)
    assert len(samples) == 30
    assert sum(1 for s in samples if s["id"].startswith("SMP-RND-")) == 24


def test_p000_conflict_resolution(params, payload):
    analysis = analyze_text(_sample(payload, "SMP-000-PROMPT")["text"], params)
    cf = [c for c in analysis["conflicts"] if c["type"] == "interval_disjoint"][0]
    safe = cf["safe"]
    assert safe["adopted_range"] == [12.0, 13.0]
    assert safe["winner_claim"] == "C004"
    assert set(safe["adopted_constraint_ids"]) == {"C004", "C005"}
    assert safe["retained_alternative_ids"] == ["C009"]


def test_thick_safe_clips_to_2_2(params, payload):
    analysis = analyze_text(_sample(payload, "SMP-DEG-THICK")["text"], params)
    cf = [c for c in analysis["conflicts"] if c["type"] == "thickness_below_process_min"][0]
    assert cf["region"] == "lower_bout"
    assert cf["safe"]["adopted_value"] == 2.2
    assert cf["process_range_mm"] == [2.2, 3.4]
    result = evaluate_sample(_sample(payload, "SMP-DEG-THICK"), params, SEED, "safe",
                             grid_h=2.0, with_mesh=False, analysis=analysis)
    assert not [f for f in result["verification"]["findings"] if f["type"] == "thickness_oob"]


def test_conflict_sample_retains_loser(params, payload):
    analysis = analyze_text(_sample(payload, "SMP-DEG-CONFLICT")["text"], params)
    cf = [c for c in analysis["conflicts"] if c["type"] == "interval_disjoint"][0]
    assert cf["safe"]["adopted_rule_ids"] == ["KW-TIMBRE-RICH", "KW-TIMBRE-WARM"]
    assert cf["safe"]["retained_alternative_ids"] == ["C009", "C010"]


def test_vector_dim_and_determinism(params, payload):
    sample = _sample(payload, "SMP-000-PROMPT")
    analysis = analyze_text(sample["text"], params)
    v1 = encode_vector(analysis, sample["id"], SEED, "safe", params)
    v2 = encode_vector(analysis, sample["id"], SEED, "safe", params)
    assert len(v1) == VECTOR_DIM == 41
    assert v1 == v2


def test_p000_safe_legal_and_tables(params, payload):
    result = evaluate_sample(_sample(payload, "SMP-000-PROMPT"), params, SEED, "safe",
                             grid_h=2.0, with_mesh=False)
    v = result["verification"]
    assert v["legal"] is True
    assert v["thickness_compliance"] == "10/10"
    assert len(v["stations"]) == 250
    assert 12.0 <= v["cavity_volume_L"] <= 13.0
    counts_a = [r.occupied_voxels for r in result["voxel"].rounds]
    result2 = evaluate_sample(_sample(payload, "SMP-000-PROMPT"), params, SEED, "safe",
                              grid_h=2.0, with_mesh=False)
    counts_b = [r.occupied_voxels for r in result2["voxel"].rounds]
    assert counts_a == counts_b


@pytest.mark.parametrize("sid,policy,ftype,ax,ay,tol", [
    ("SMP-DEG-THICK", "faithful", "thickness_oob", 80.64, -81.97, 15.0),
    ("SMP-DEG-SELFINT", "safe", "self_intersection", 253.0, 131.0, 30.0),
    ("SMP-DEG-BROKEN", "safe", "contour_broken", 241.0, 120.0, 35.0),
    ("SMP-DEG-RATIO", "faithful", "ratio_infeasible", 280.0, 0.0, 200.0),
])
def test_degradation_anchors(params, payload, sid, policy, ftype, ax, ay, tol):
    result = evaluate_sample(_sample(payload, sid), params, SEED, policy,
                             grid_h=2.0, with_mesh=False)
    best, dist = None, float("inf")
    for f in result["verification"]["findings"]:
        if f["type"] != ftype:
            continue
        d = math.hypot(f["location"]["x"] - ax, f["location"]["y"] - ay)
        if d < dist:
            dist, best = d, f
    assert best is not None and dist <= tol


def test_incremental_matches_full_regen(tmp_path, params, payload):
    sample = _sample(payload, "SMP-000-PROMPT")
    gen = generate_scheme(sample=sample, payload=payload, params=params, seed=SEED,
                          policy="safe", root=tmp_path / "plans", grid_h=2.0, with_mesh=False)
    canon = gen["dir"]
    diff = modify_scheme(tmp_path / "plans", canon,
                         {"part": "back", "region": "lower_bout", "delta_mm": 0.6,
                          "write_mesh": False}, out_root=tmp_path / "plans")
    assert diff["blocks"] == 1
    assert diff["full_regen_compare"]["equal"] is True
    assert diff["full_regen_compare"]["mismatch_voxels"] == 0


def test_acceptance_check_names_complete():
    assert len(CHECK_NAMES) == 31
    assert len(set(CHECK_NAMES)) == 31
