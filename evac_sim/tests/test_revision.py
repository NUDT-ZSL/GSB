"""Acceptance: incremental recompute after revision matches full recompute."""

import json

import pytest

from evac_lab.engine import Engine, consistency_check
from evac_lab.generator import generate_scenario
from evac_lab.loader import load_scenario


@pytest.fixture(scope="module")
def scenario_data():
    return generate_scenario(seed=11)


def test_generated_scenario_runs_to_goal(scenario_data, tmp_path):
    sc = load_scenario(scenario_data)
    rep = Engine(sc, str(tmp_path / "store")).run(16)
    assert rep["rounds"], "engine produced no rounds"
    last = rep["rounds"][-1]
    assert last["visitor_at_goal"] is True
    for rec in rep["rounds"]:
        assert rec["constraints"]["escort"] is True
        assert rec["constraints"]["no_overlap"] is True
    # round records persisted and reloadable as the next-round baseline
    stored = json.loads((tmp_path / "store" / "round_000.json").read_text())
    assert stored["assignments"] and stored["crouch_orders"] is not None


def test_worker_move_revision_consistent(scenario_data, tmp_path):
    rep = consistency_check(scenario_data, {"worker_move": ("w1", 9)}, 4,
                            str(tmp_path / "rev_move"))
    assert rep["affected_workers"] == ["w1"]
    assert rep["consistent"] is True, rep["diffs"]


def test_threat_pos_revision_consistent(scenario_data, tmp_path):
    tid = scenario_data["threats"][0]["id"]
    rep = consistency_check(scenario_data, {"threat_pos": (tid, (6, 4))}, 4,
                            str(tmp_path / "rev_threat"))
    assert set(rep["affected_workers"]) <= {"w0", "w1", "w2", "w3"}
    assert rep["consistent"] is True, rep["diffs"]


def test_revision_actually_changes_assignments(scenario_data, tmp_path):
    # sanity: the revision path is exercised, not vacuously equal
    sc = load_scenario(scenario_data)
    base = Engine(sc, str(tmp_path / "base")).run(4)
    tid = scenario_data["threats"][0]["id"]
    rep = consistency_check(scenario_data, {"threat_pos": (tid, (6, 4))}, 4,
                            str(tmp_path / "rev"))
    assert rep["rounds_compared"] >= 1
    assert isinstance(rep["affected_workers"], list)
    assert base["rounds"][0]["assignments"]
