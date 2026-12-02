"""Acceptance: per-cell reachability reason codes are individually traceable."""

from evac_lab.loader import load_scenario
from evac_lab.model import R_DISCONNECTED, R_MOVE, R_VOLUME
from evac_lab.reachability import candidate_report


def _scenario():
    return load_scenario({
        "seed": 2,
        "grid": {"width": 5, "height": 5},
        "workstations": [{"id": "ws0", "origin": [2, 2], "size": [1, 1],
                          "occlusion_height": 1.5}],
        # walls enclose cell (4,4): its only entries (3,4) and (4,3) are walls
        "walls": [[3, 3], [3, 4], [4, 3]],
        "workers": [{"id": "w0", "pos": [0, 0], "move": 2, "priority": 0}],
        "visitor": {"pos": [0, 1], "goal": [4, 0], "move": 2},
        "threats": [{"id": "t0", "pos": [4, 0], "eye_height": 2.5,
                     "range": 9.0, "sector_deg": 360.0, "facing_deg": 0.0}],
    })


def test_reason_codes_per_cell():
    sc = _scenario()
    rep = candidate_report(sc, sc.workers[0])
    unreach = {tuple(e["cell"]): e for e in rep["unreachable"]}
    reach = {tuple(e["cell"]): e for e in rep["reachable"]}

    assert (2, 2) in unreach and unreach[(2, 2)]["reason"] == R_VOLUME
    assert (4, 4) in unreach and unreach[(4, 4)]["reason"] == R_DISCONNECTED
    assert (3, 3) in unreach and unreach[(3, 3)]["reason"] == R_DISCONNECTED
    e = unreach[(0, 4)]
    assert e["reason"] == R_MOVE and e["dist"] == 4 and e["move"] == 2
    assert (1, 1) in reach and reach[(1, 1)]["dist"] == 2
    # every grid cell is classified exactly once
    assert len(reach) + len(unreach) == 25
