"""Three-point ray occlusion test (worker stance point, threat source, cover cell).

For every grid cell and every threat source a ray is cast from the threat eye
point to the cell centre.  Each workstation bounding volume crossed by the ray
is tested with a 2D slab intersection; the ray height at the crossing interval
is compared against the volume occlusion height:

  FULL     - ray blocked while standing (or threat out of range / sector)
  PARTIAL  - blocked only while crouching
  EXPOSED  - not blocked in either stance
"""

import math

import numpy as np

from .model import (CROUCH_HEIGHT, STAND_HEIGHT, TIER_EXPOSED, TIER_FULL,
                    TIER_PARTIAL, TIER_SCORE)

_EPS = 1e-9


def _ang_diff(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


def _crossing(p0, p1, box):
    """2D slab intersection of segment p0->p1 with AABB box.

    Returns (t_enter, t_exit) clipped to [0, 1] or None.
    """
    d = p1 - p0
    t0, t1 = 0.0, 1.0
    for ax in range(2):
        lo, hi = box[ax], box[ax + 2]
        if abs(d[ax]) < _EPS:
            if p0[ax] < lo or p0[ax] > hi:
                return None
        else:
            ta = (lo - p0[ax]) / d[ax]
            tb = (hi - p0[ax]) / d[ax]
            t0 = max(t0, min(ta, tb))
            t1 = min(t1, max(ta, tb))
            if t0 > t1 + _EPS:
                return None
    if t1 <= _EPS or t0 >= 1.0 - _EPS:
        return None
    return max(t0, 0.0), min(t1, 1.0)


class OcclusionIndex:
    """Per-cell, per-threat occlusion tiers and composite cover scores.

    Occlusion depends only on (threat, cell), not on worker positions, so the
    index is built once per scenario.  A ``cache`` mapping threat id to a
    previously computed table may be supplied; threats present in the cache
    are reused verbatim (incremental recompute after a threat revision).
    """

    def __init__(self, scenario, cache=None):
        self.scenario = scenario
        self._volumes = [
            (ws.wid, np.array(ws.box, dtype=float), ws.occlusion_height)
            for ws in scenario.workstations
        ]
        cache = cache or {}
        self._tables = {}
        for th in scenario.threats:
            if th.tid in cache:
                self._tables[th.tid] = {
                    (tuple(map(int, k.split(","))) if isinstance(k, str) else tuple(k)): v
                    for k, v in cache[th.tid].items()
                }
            else:
                self._tables[th.tid] = {
                    c: self._eval(th, c) for c in scenario.all_cells()
                }

    def cache_view(self):
        return self._tables

    def entry(self, tid, cell):
        return self._tables[tid][tuple(cell)]

    def tiers(self, cell):
        return {tid: self.entry(tid, cell)["tier"] for tid in self._tables}

    def score(self, cell):
        return sum(TIER_SCORE[self.entry(tid, cell)["tier"]] for tid in self._tables)

    def _eval(self, th, cell):
        p0 = np.array([th.pos[0] + 0.5, th.pos[1] + 0.5])
        p1 = np.array([cell[0] + 0.5, cell[1] + 0.5])
        vec = p1 - p0
        dist = float(np.hypot(vec[0], vec[1]))
        base = {"distance": round(dist, 4)}
        if dist > th.rng + _EPS:
            return {**base, "tier": TIER_FULL, "reason": "out_of_range"}
        if th.sector_deg < 360.0 - _EPS and dist > _EPS:
            ang = math.degrees(math.atan2(float(vec[1]), float(vec[0])))
            if abs(_ang_diff(ang, th.facing_deg)) > th.sector_deg / 2.0 + _EPS:
                return {**base, "tier": TIER_FULL, "reason": "out_of_sector"}
        stand = self._blocked(th, p0, p1, STAND_HEIGHT)
        if stand:
            wid, za, zb = stand
            return {**base, "tier": TIER_FULL, "reason": "volume_block",
                    "blocker": wid, "ray_heights": [za, zb], "stance": "stand"}
        crouch = self._blocked(th, p0, p1, CROUCH_HEIGHT)
        if crouch:
            wid, za, zb = crouch
            return {**base, "tier": TIER_PARTIAL, "reason": "crouch_block",
                    "blocker": wid, "ray_heights": [za, zb], "stance": "crouch"}
        return {**base, "tier": TIER_EXPOSED, "reason": "line_of_sight"}

    def _blocked(self, th, p0, p1, stance_h):
        for wid, box, height in self._volumes:
            cross = _crossing(p0, p1, box)
            if cross is None:
                continue
            a, b = cross
            za = th.eye_height + (stance_h - th.eye_height) * a
            zb = th.eye_height + (stance_h - th.eye_height) * b
            if height >= max(za, zb) - _EPS:
                return wid, round(float(za), 4), round(float(zb), 4)
        return None
