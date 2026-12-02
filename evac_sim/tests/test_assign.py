"""Acceptance: contention and visitor-exposure samples drive arbitration."""

import pytest

from evac_lab.assign import solve_assignment
from evac_lab.errors import ConflictError
from evac_lab.loader import load_scenario
from evac_lab.occlusion import OcclusionIndex
from evac_lab.reachability import candidate_report


def _contention_scenario():
    # single volume west of the threat: cell (4,2) is the only FULL-cover cell
    return load_scenario({
        "seed": 3,
        "grid": {"width": 8, "height": 5},
        "workstations": [{"id": "ws0", "origin": [5, 2], "size": [1, 1],
                          "occlusion_height": 2.2}],
        "workers": [
            {"id": "w0", "pos": [0, 2], "move": 10, "priority": 0},
            {"id": "w1", "pos": [0, 1], "move": 10, "priority": 1},
        ],
        "visitor": {"pos": [4, 0], "goal": [7, 4], "move": 2},
        "threats": [{"id": "t0", "pos": [7, 2], "eye_height": 2.5,
                     "range": 20.0, "sector_deg": 360.0, "facing_deg": 0.0}],
    })


def _solve(sc):
    occ = OcclusionIndex(sc)
    reach = {w.wid: candidate_report(sc, w) for w in sc.workers}
    sol = solve_assignment(sc, sc.workers, occ, reach, sc.visitor_pos)
    return sol, occ, reach


def test_contention_arbitrated_by_priority():
    sc = _contention_scenario()
    sol, occ, reach = _solve(sc)
    # both workers share the same reachable set and hence the same best cell
    cells0 = [tuple(e["cell"]) for e in reach["w0"]["reachable"]]
    best = max(cells0, key=lambda c: (occ.score(c), -c[0], -c[1]))
    assert occ.score(best) == 1.0  # FULL cover against the only threat

    cont = [c for c in sol["conflicts"] if c["type"] == "CONTENTION"]
    assert len(cont) == 1
    assert cont[0]["cell"] == list(best)
    assert sorted(cont[0]["workers"]) == ["w0", "w1"]

    # higher priority (lower number) wins the contested cell
    assert sol["assignments"]["w0"] == best
    assert sol["assignments"]["w1"] != best

    arb = [a for a in sol["arbitration"] if a["rule"] == "worker_priority"]
    assert arb and arb[0]["winner"] == "w0" and arb[0]["losers"] == ["w1"]

    rej = [r for r in sol["rejected"] if r["worker"] == "w1"]
    assert rej and rej[0]["cell"] == list(best)
    assert rej[0]["reason"] == "contention_lost_to:w0"

    ev = sol["evidence"]
    assert ev["constraints"]["escort"] and ev["constraints"]["no_overlap"]
    assert ev["unique"] is True


def test_visitor_exposure_triggers_safety_first_rule():
    sc = _contention_scenario()
    sol, occ, _ = _solve(sc)
    # hand-checked: ray from threat (7.5,2.5) to visitor cell (4.5,0.5)
    # passes below the volume -> visitor cell is EXPOSED
    assert occ.tiers((4, 0))["t0"] == "EXPOSED"
    expo = [c for c in sol["conflicts"] if c["type"] == "VISITOR_EXPOSURE"]
    assert expo and expo[0]["cell"] == [4, 0] and expo[0]["threats"] == ["t0"]
    arb = [a for a in sol["arbitration"] if a["rule"] == "visitor_safety_first"]
    assert arb and arb[0]["escorts"]
    # at least one escort stands on the 8-ring around the visitor cell
    assert any(
        max(abs(sol["assignments"][e][0] - 4),
            abs(sol["assignments"][e][1] - 0)) == 1
        for e in arb[0]["escorts"]
    )


def test_unresolvable_escort_raises_e_conflict():
    sc = load_scenario({
        "seed": 4,
        "grid": {"width": 5, "height": 5},
        # visitor at (2,2) with its whole 8-ring blocked by volumes
        "workstations": [
            {"id": f"ws{i}", "origin": list(c), "size": [1, 1],
             "occlusion_height": 1.5}
            for i, c in enumerate([(1, 1), (2, 1), (3, 1), (1, 2), (3, 2),
                                   (1, 3), (2, 3), (3, 3)])
        ],
        "workers": [
            {"id": "w0", "pos": [0, 0], "move": 10, "priority": 0},
            {"id": "w1", "pos": [4, 4], "move": 10, "priority": 1},
        ],
        "visitor": {"pos": [2, 2], "goal": [0, 4], "move": 2},
        "threats": [{"id": "t0", "pos": [4, 0], "eye_height": 2.5,
                     "range": 20.0, "sector_deg": 360.0, "facing_deg": 0.0}],
    })
    occ = OcclusionIndex(sc)
    reach = {w.wid: candidate_report(sc, w) for w in sc.workers}
    with pytest.raises(ConflictError) as ei:
        solve_assignment(sc, sc.workers, occ, reach, sc.visitor_pos)
    assert ei.value.code == "E_CONFLICT"
    assert ei.value.contesting and ei.value.contesting[0]["cell"] == [2, 2]
