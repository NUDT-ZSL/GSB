"""Grid terrain model and spatial query components.

Coordinate convention (declared in the generated input files and applied by
the kernel):

* A grid has ``rows`` (axis ``y``, row index ``r``) and ``cols`` (axis
  ``x``, column index ``c``).
* Cell ``(r, c)`` is the half-open square
  ``[c, c + 1) x [r, r + 1)`` in continuous ``(x, y)`` space.
* An integer query coordinate ``(x, y)`` therefore maps to cell
  ``(r=y, c=x)`` when ``0 <= x < cols`` and ``0 <= y < rows``.
* A point exactly on an integer grid line is attributed to the cell on the
  increasing-coordinate side (``floor`` semantics, the declared
  ``half_open_floor`` rule).  This makes midpoint-on-grid-boundary cases
  deterministic.

All geometry used for verdicts is evaluated with :class:`fractions.Fraction`
or exact integer arithmetic, so boundary decisions never depend on float
rounding.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Dict, List, Optional, Sequence, Tuple

from .errors import ParaError

TERRAIN_PASSABLE = "passable"
TERRAIN_OBSTACLE = "obstacle"
TERRAIN_RESTRICTED = "restricted"
TERRAIN_OUTSIDE = "outside"

CODE_TO_TERRAIN = {
    "P": TERRAIN_PASSABLE,
    "O": TERRAIN_OBSTACLE,
    "R": TERRAIN_RESTRICTED,
}

TERRAIN_LABELS = {
    TERRAIN_PASSABLE: "可通行",
    TERRAIN_OBSTACLE: "障碍",
    TERRAIN_RESTRICTED: "禁入区",
    TERRAIN_OUTSIDE: "栅格外",
}


def is_real_int(value) -> bool:
    """True for genuine ints (excludes ``bool`` which is an int subclass)."""
    return isinstance(value, int) and not isinstance(value, bool)


def to_number(value) -> Fraction:
    """Coerce a coordinate to an exact :class:`Fraction`."""
    if isinstance(value, Fraction):
        return value
    if is_real_int(value):
        return Fraction(value)
    return Fraction(float(value))


def num6(value: Fraction | float) -> int | float:
    """Serialize an exact/rational number as int when integral else float."""
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return value.numerator
        rounded = round(float(value), 6)
    else:
        rounded = round(float(value), 6)
    if isinstance(rounded, float) and rounded.is_integer():
        return int(rounded)
    return rounded


class SpatialGrid:
    """Immutable raster grid with terrain codes and zone grouping."""

    def __init__(
        self,
        rows: int,
        cols: int,
        codes: Sequence[Sequence[str]],
        zone_of: Dict[Tuple[int, int], str],
        zone_labels: Optional[Dict[str, str]] = None,
    ):
        self.rows = rows
        self.cols = cols
        self._codes = [list(row) for row in codes]
        self._zone_of = dict(zone_of)
        self._zone_labels = dict(zone_labels or {})

    @property
    def zone_ids(self) -> List[str]:
        return sorted(set(self._zone_of.values()))

    def in_bounds_rc(self, r: int, c: int) -> bool:
        return 0 <= r < self.rows and 0 <= c < self.cols

    def terrain_at_rc(self, r: int, c: int) -> str:
        if not self.in_bounds_rc(r, c):
            return TERRAIN_OUTSIDE
        return CODE_TO_TERRAIN[self._codes[r][c]]

    def zone_at_rc(self, r: int, c: int) -> Optional[str]:
        return self._zone_of.get((r, c))

    def zone_label(self, zone_id: str) -> Optional[str]:
        return self._zone_labels.get(zone_id)

    def cell_ref(self, r: int, c: int) -> dict:
        """JSON-ready cell descriptor for row/column indices."""
        in_grid = self.in_bounds_rc(r, c)
        return {
            "r": r,
            "c": c,
            "terrain": self.terrain_at_rc(r, c) if in_grid else TERRAIN_OUTSIDE,
            "terrain_label": TERRAIN_LABELS[
                self.terrain_at_rc(r, c) if in_grid else TERRAIN_OUTSIDE
            ],
            "zone_id": self.zone_at_rc(r, c) if in_grid else None,
            "in_grid": in_grid,
        }


def query_cell(grid: SpatialGrid, x: int, y: int) -> dict:
    """Pure query 1: integer coordinate ``(x, y)`` -> owning cell attributes.

    Raises :class:`ParaError` (``E_PARA``) when a parameter is not an integer
    or the coordinate lies outside the raster domain.
    """
    if not is_real_int(x):
        raise ParaError("坐标 x 必须为整数", object_id="spatial.query_cell", field="x")
    if not is_real_int(y):
        raise ParaError("坐标 y 必须为整数", object_id="spatial.query_cell", field="y")
    if not (0 <= x < grid.cols and 0 <= y < grid.rows):
        raise ParaError(
            f"坐标 ({x},{y}) 超出栅格范围 x∈[0,{grid.cols - 1}] y∈[0,{grid.rows - 1}]",
            object_id="spatial.query_cell",
            field="x,y",
        )
    return grid.cell_ref(y, x)


def query_cells_within_radius(
    grid: SpatialGrid, x: int, y: int, radius: int
) -> List[dict]:
    """Pure query 2: cells whose anchor ``(c, r)`` is within ``radius``.

    Distance is the Euclidean distance between the cell anchor coordinate
    ``(c, r)`` and the query coordinate ``(x, y)``; the radius boundary is
    included (``<=``, declared ``radius_boundary=include`` rule).  Results
    are sorted by ``(r, c)`` ascending and are identical on repeated calls.
    """
    if not is_real_int(x):
        raise ParaError("坐标 x 必须为整数", object_id="spatial.query_radius", field="x")
    if not is_real_int(y):
        raise ParaError("坐标 y 必须为整数", object_id="spatial.query_radius", field="y")
    if not is_real_int(radius) or radius <= 0:
        raise ParaError(
            "半径 radius 必须为正整数",
            object_id="spatial.query_radius",
            field="radius",
        )
    if not (0 <= x < grid.cols and 0 <= y < grid.rows):
        raise ParaError(
            f"查询中心 ({x},{y}) 超出栅格范围 x∈[0,{grid.cols - 1}] y∈[0,{grid.rows - 1}]",
            object_id="spatial.query_radius",
            field="x,y",
        )
    r2 = radius * radius
    result: List[dict] = []
    for r in range(grid.rows):
        for c in range(grid.cols):
            dist_sq = (c - x) ** 2 + (r - y) ** 2
            if dist_sq <= r2:
                ref = grid.cell_ref(r, c)
                ref["distance_sq"] = dist_sq
                ref["distance"] = num6(math.sqrt(dist_sq))
                result.append(ref)
    result.sort(key=lambda cell: (cell["r"], cell["c"]))
    return result


def _cell_at_point(grid: Optional[SpatialGrid], px: Fraction, py: Fraction) -> dict:
    """Attribute a continuous point to a cell under half-open floor rule."""
    c = math.floor(px)
    r = math.floor(py)
    if grid is None:
        return {"r": r, "c": c, "terrain": TERRAIN_OUTSIDE, "zone_id": None, "in_grid": False}
    return grid.cell_ref(r, c)


def _critical_parameters(z0: Fraction, z1: Fraction) -> List[Fraction]:
    """All ``t in [0,1]`` where ``z(t)`` crosses an integer grid line."""
    delta = z1 - z0
    crit = {Fraction(0), Fraction(1)}
    if delta != 0:
        lo = min(z0, z1)
        hi = max(z0, z1)
        for k in range(math.floor(lo), math.ceil(hi) + 1):
            t = (Fraction(k) - z0) / delta
            if 0 < t < 1:
                crit.add(t)
    return sorted(crit)


def traverse_segment(
    grid: Optional[SpatialGrid],
    a: Sequence,
    b: Sequence,
) -> dict:
    """Walk the segment ``a -> b`` across the integer cell grid exactly.

    The segment is split at every parameter where ``x(t)`` or ``y(t)`` hits
    an integer grid line.  Each open sub-interval lies inside exactly one
    cell; its midpoint identifies that cell.  Endpoint cells are added with
    the declared half-open attribution so sampled positions on boundaries are
    never lost.  Consecutive duplicate cells are collapsed for the ordered
    ``sequence`` while the raw enumeration is kept for audit transparency.

    The case where the *segment midpoint* lies exactly on a grid boundary is
    recorded in ``boundary_cases`` together with the attributed cell.
    """
    ax, ay = to_number(a[0]), to_number(a[1])
    bx, by = to_number(b[0]), to_number(b[1])
    dx, dy = bx - ax, by - ay

    crit_x = _critical_parameters(ax, bx)
    crit_y = _critical_parameters(ay, by)
    critical = sorted(set(crit_x) | set(crit_y))

    raw_cells: List[dict] = [_cell_at_point(grid, ax, ay)]
    crossings: List[dict] = []

    for idx, t in enumerate(critical):
        if idx > 0:
            t_prev = critical[idx - 1]
            t_mid = (t_prev + t) / 2
            px = ax + t_mid * dx
            py = ay + t_mid * dy
            raw_cells.append(_cell_at_point(grid, px, py))
        if 0 < t < 1:
            px = ax + t * dx
            py = ay + t * dy
            lines = []
            if px.denominator == 1 and px.numerator == px:
                lines.append({"axis": "x", "line": px.numerator})
            if py.denominator == 1:
                lines.append({"axis": "y", "line": py.numerator})
            crossings.append(
                {
                    "t": num6(t),
                    "t_frac": [t.numerator, t.denominator],
                    "point": [num6(px), num6(py)],
                    "grid_lines": lines,
                    "vertex": len(lines) == 2,
                }
            )
    raw_cells.append(_cell_at_point(grid, bx, by))

    sequence: List[dict] = []
    for cell in raw_cells:
        if not sequence or (sequence[-1]["r"], sequence[-1]["c"]) != (
            cell["r"],
            cell["c"],
        ):
            sequence.append(cell)

    mid_x = (ax + bx) / 2
    mid_y = (ay + by) / 2
    midpoint = [num6(mid_x), num6(mid_y)]
    boundary_cases: List[dict] = []
    mid_cell = _cell_at_point(grid, mid_x, mid_y)
    if mid_x.denominator == 1:
        boundary_cases.append(
            {
                "location": "segment_midpoint",
                "axis": "x",
                "grid_line": mid_x.numerator,
                "midpoint": midpoint,
                "attributed_cell": [mid_cell["r"], mid_cell["c"]],
                "rule": "half_open_floor",
            }
        )
    if mid_y.denominator == 1:
        boundary_cases.append(
            {
                "location": "segment_midpoint",
                "axis": "y",
                "grid_line": mid_y.numerator,
                "midpoint": midpoint,
                "attributed_cell": [mid_cell["r"], mid_cell["c"]],
                "rule": "half_open_floor",
            }
        )
    if mid_x.denominator == 1 and mid_y.denominator == 1:
        boundary_cases.append(
            {
                "location": "segment_midpoint_vertex",
                "axis": "both",
                "grid_line": [mid_x.numerator, mid_y.numerator],
                "midpoint": midpoint,
                "attributed_cell": [mid_cell["r"], mid_cell["c"]],
                "rule": "half_open_floor",
            }
        )

    restricted: List[List[int]] = []
    obstacles: List[List[int]] = []
    for cell in sequence:
        coord = [cell["r"], cell["c"]]
        if cell.get("in_grid") and cell["terrain"] == TERRAIN_RESTRICTED:
            if coord not in restricted:
                restricted.append(coord)
        if cell.get("in_grid") and cell["terrain"] == TERRAIN_OBSTACLE:
            if coord not in obstacles:
                obstacles.append(coord)

    return {
        "start": [num6(ax), num6(ay)],
        "end": [num6(bx), num6(by)],
        "midpoint": midpoint,
        "cell_sequence": [[cell["r"], cell["c"]] for cell in sequence],
        "cells": sequence,
        "raw_cell_sequence": [[cell["r"], cell["c"]] for cell in raw_cells],
        "grid_crossings": crossings,
        "boundary_cases": boundary_cases,
        "restricted_cells": restricted,
        "obstacle_cells": obstacles,
    }


def min_distance_point_segment(px, py, ax, ay, bx, by) -> float:
    """Minimum Euclidean distance from point P to segment AB (float)."""
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    length_sq = vx * vx + vy * vy
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / length_sq))
    qx, qy = ax + t * vx, ay + t * vy
    return math.hypot(px - qx, py - qy)
