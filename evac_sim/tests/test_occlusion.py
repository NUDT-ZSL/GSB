"""Acceptance: hand-computed ray occlusion tiers drive the cover scoring.

Geometry used below (all hand-verified):
  threat eye at cell (0,1) -> point (0.5, 1.5), eye height 2.0
  volume ws0 occupies cell (2,1) -> box x in [2,3], y in [1,2]
  target cell (4,1) -> point (4.5, 1.5)
  ray enters the volume at t=0.375, exits at t=0.625
  standing height 1.6: ray heights 1.85 / 1.75  -> need H >= 1.85 for FULL
  crouching height 0.7: ray heights 1.5125 / 1.1875 -> need H >= 1.5125
"""

from evac_lab.loader import load_scenario
from evac_lab.model import (CROUCH_HEIGHT, STAND_HEIGHT, TIER_EXPOSED,
                            TIER_FULL, TIER_PARTIAL)
from evac_lab.occlusion import OcclusionIndex


def _scenario(occ_height, threat_range=10.0, sector=360.0, facing=0.0):
    return load_scenario({
        "seed": 1,
        "grid": {"width": 6, "height": 3},
        "workstations": [{"id": "ws0", "origin": [2, 1], "size": [1, 1],
                          "occlusion_height": occ_height}],
        "workers": [{"id": "w0", "pos": [0, 0], "move": 5, "priority": 0}],
        "visitor": {"pos": [0, 2], "goal": [5, 2], "move": 2},
        "threats": [{"id": "t0", "pos": [0, 1], "eye_height": 2.0,
                     "range": threat_range, "sector_deg": sector,
                     "facing_deg": facing}],
    })


def test_hand_computed_tiers():
    # H = 1.9 >= 1.85 (standing ray entry height) -> fully blocked
    occ = OcclusionIndex(_scenario(1.9))
    e = occ.entry("t0", (4, 1))
    assert e["tier"] == TIER_FULL and e["reason"] == "volume_block"
    assert e["blocker"] == "ws0"
    assert e["ray_heights"] == [1.85, 1.75]

    # 1.5125 <= H = 1.7 < 1.85 -> blocked only when crouching
    occ = OcclusionIndex(_scenario(1.7))
    e = occ.entry("t0", (4, 1))
    assert e["tier"] == TIER_PARTIAL and e["reason"] == "crouch_block"
    assert e["ray_heights"] == [1.5125, 1.1875]

    # H = 1.0 below the crouching ray -> exposed
    occ = OcclusionIndex(_scenario(1.0))
    assert occ.entry("t0", (4, 1))["tier"] == TIER_EXPOSED


def test_ray_heights_match_hand_calculation():
    occ = OcclusionIndex(_scenario(1.9))
    e = occ.entry("t0", (4, 1))
    eye, t_enter, t_exit = 2.0, 0.375, 0.625
    za = eye + (STAND_HEIGHT - eye) * t_enter
    zb = eye + (STAND_HEIGHT - eye) * t_exit
    assert e["ray_heights"] == [round(za, 4), round(zb, 4)]
    zc = eye + (CROUCH_HEIGHT - eye) * t_enter
    assert round(zc, 4) == 1.5125


def test_out_of_range_and_sector_count_as_full():
    occ = OcclusionIndex(_scenario(1.0, threat_range=2.0))
    e = occ.entry("t0", (4, 1))
    assert e["tier"] == TIER_FULL and e["reason"] == "out_of_range"

    # facing east (+x), 90-degree sector: cell (0,0) lies due north -> outside
    occ = OcclusionIndex(_scenario(1.0, sector=90.0, facing=0.0))
    e = occ.entry("t0", (0, 0))
    assert e["tier"] == TIER_FULL and e["reason"] == "out_of_sector"
    # cell (4,1) is dead ahead -> inside the sector, still exposed (H=1.0)
    assert occ.entry("t0", (4, 1))["tier"] == TIER_EXPOSED


def test_composite_score():
    data = {
        "seed": 1,
        "grid": {"width": 6, "height": 3},
        "workstations": [{"id": "ws0", "origin": [2, 1], "size": [1, 1],
                          "occlusion_height": 1.7}],
        "workers": [{"id": "w0", "pos": [0, 0], "move": 5, "priority": 0}],
        "visitor": {"pos": [0, 2], "goal": [5, 2], "move": 2},
        "threats": [
            {"id": "t0", "pos": [0, 1], "eye_height": 2.0, "range": 10.0,
             "sector_deg": 360.0, "facing_deg": 0.0},
            {"id": "t1", "pos": [5, 1], "eye_height": 2.0, "range": 10.0,
             "sector_deg": 360.0, "facing_deg": 0.0},
        ],
    }
    occ = OcclusionIndex(load_scenario(data))
    # cell (4,1): PARTIAL vs t0 (0.5) + EXPOSED vs t1 (0.0) = 0.5
    assert occ.tiers((4, 1)) == {"t0": TIER_PARTIAL, "t1": TIER_EXPOSED}
    assert occ.score((4, 1)) == 0.5
