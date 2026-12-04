from __future__ import annotations

import csv

import numpy as np

from coral_station.config import ProjectPaths
from coral_station.utils import load_json


def _params(project):
    paths = ProjectPaths(project)
    return {row["quad_id"]: row for row in csv.DictReader(open(paths.params_csv))}


def test_gains_recover_known_attenuation(project, cfg):
    paths = ProjectPaths(project)
    truth = load_json(paths.truth_json)
    for qid, truth_quad in truth["quadrats"].items():
        row = _params(project).get(qid)
        if row is None or row["valid"] in ("False", False):
            continue
        estimated = np.array([float(row[f"gain_{c}"]) for c in "rgb"])
        ideal = np.asarray(truth_quad["ideal_gain"])
        flags = row["clamp_flags"] or ""
        for channel, (est, ideal_value) in enumerate(zip(estimated, ideal)):
            name = "rgb"[channel]
            if name in flags:
                assert est in (cfg.gain_min, cfg.gain_max)
            else:
                assert abs(est - ideal_value) / ideal_value < 0.10


def test_baseline_matches_known_backscatter(project):
    paths = ProjectPaths(project)
    truth = load_json(paths.truth_json)
    for qid, truth_quad in truth["quadrats"].items():
        row = _params(project).get(qid)
        if row is None or row["valid"] in ("False", False):
            continue
        estimated = np.array([float(row[f"baseline_{c}"]) for c in "rgb"])
        assert np.max(np.abs(estimated - np.asarray(truth_quad["backscatter"]))) < 0.04


def test_clamp_records_reason_and_bounds(project, cfg):
    rows = _params(project)
    clamped = [qid for qid, row in rows.items() if row["clamp_flags"]]
    assert clamped, "deep-bin red gain should hit the configured upper limit"
    for qid in clamped:
        row = rows[qid]
        assert row["clamp_reasons"]
        for channel in row["clamp_flags"]:
            value = float(row[f"gain_{channel}"])
            assert cfg.gain_min <= value <= cfg.gain_max


def test_neutral_card_spread_narrows_and_no_alias(project):
    paths = ProjectPaths(project)
    check = load_json(paths.correction_check_json)
    for qid, item in check["checks"].items():
        if not item.get("valid"):
            continue
        assert item["spread_narrowed"]
        assert item["neutral_spread_after"] < item["neutral_spread_before"]
    assert check["aliased_quadrats"] == []
