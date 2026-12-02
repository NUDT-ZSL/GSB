"""Deterministic scenario file loading and validation.

Validation is atomic: the Scenario object is only constructed after every
field has been checked, so a failed load leaves no half-initialised state.
"""

import json
import math

from .errors import RangeError, SchemaError
from .model import Scenario, Threat, Worker, Workstation


def _req(d, key, path):
    if not isinstance(d, dict) or key not in d:
        raise SchemaError(field=f"{path}.{key}" if path else key,
                          detail="missing required field")
    return d[key]


def _number(v, field, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise RangeError(field=field, detail=f"expected number, got {v!r}")
    if not math.isfinite(v):
        raise RangeError(field=field, detail=f"non-finite value {v!r}")
    v = float(v)
    if lo is not None and v < lo:
        raise RangeError(field=field, detail=f"value {v} below minimum {lo}")
    if hi is not None and v > hi:
        raise RangeError(field=field, detail=f"value {v} above maximum {hi}")
    return v


def _int(v, field, lo=None):
    if isinstance(v, bool) or not isinstance(v, int):
        raise SchemaError(field=field, detail=f"expected integer, got {v!r}")
    if lo is not None and v < lo:
        raise RangeError(field=field, detail=f"value {v} below minimum {lo}")
    return v


def _cell(v, field):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise SchemaError(field=field, detail="expected [x, y]")
    return (_int(v[0], f"{field}[0]"), _int(v[1], f"{field}[1]"))


def load_scenario(data):
    if not isinstance(data, dict):
        raise SchemaError(field="$", detail="root must be a JSON object")
    seed = _int(_req(data, "seed", ""), "seed")
    grid = _req(data, "grid", "")
    width = _int(_req(grid, "width", "grid"), "grid.width", lo=1)
    height = _int(_req(grid, "height", "grid"), "grid.height", lo=1)

    def in_grid(cell, field):
        if not (0 <= cell[0] < width and 0 <= cell[1] < height):
            raise RangeError(field=field,
                             detail=f"cell {cell} outside grid {width}x{height}")

    workstations = []
    for i, ws in enumerate(_req(data, "workstations", "")):
        path = f"workstations[{i}]"
        wid = _req(ws, "id", path)
        origin = _cell(_req(ws, "origin", path), f"{path}.origin")
        size = _cell(_req(ws, "size", path), f"{path}.size")
        if size[0] < 1 or size[1] < 1:
            raise RangeError(field=f"{path}.size", detail="size must be positive")
        occ_h = _number(_req(ws, "occlusion_height", path),
                        f"{path}.occlusion_height", lo=0.0)
        in_grid(origin, f"{path}.origin")
        in_grid((origin[0] + size[0] - 1, origin[1] + size[1] - 1), f"{path}.size")
        workstations.append(Workstation(wid, origin, size, occ_h))

    walls = set()
    for i, c in enumerate(data.get("walls", [])):
        cell = _cell(c, f"walls[{i}]")
        in_grid(cell, f"walls[{i}]")
        walls.add(cell)

    vol_cells = set()
    for ws in workstations:
        vol_cells.update(ws.cells)

    def walkable(cell, field):
        in_grid(cell, field)
        if cell in vol_cells:
            raise RangeError(field=field,
                             detail=f"cell {cell} inside workstation volume")
        if cell in walls:
            raise RangeError(field=field, detail=f"cell {cell} is a partition wall")

    workers = []
    for i, w in enumerate(_req(data, "workers", "")):
        path = f"workers[{i}]"
        wid = _req(w, "id", path)
        pos = _cell(_req(w, "pos", path), f"{path}.pos")
        walkable(pos, f"{path}.pos")
        move = _int(_req(w, "move", path), f"{path}.move", lo=0)
        prio = _int(_req(w, "priority", path), f"{path}.priority", lo=0)
        workers.append(Worker(wid, pos, move, prio))

    vis = _req(data, "visitor", "")
    vpos = _cell(_req(vis, "pos", "visitor"), "visitor.pos")
    walkable(vpos, "visitor.pos")
    vgoal = _cell(_req(vis, "goal", "visitor"), "visitor.goal")
    walkable(vgoal, "visitor.goal")
    vmove = _int(_req(vis, "move", "visitor"), "visitor.move", lo=1)

    threats = []
    for i, t in enumerate(_req(data, "threats", "")):
        path = f"threats[{i}]"
        tid = _req(t, "id", path)
        pos = _cell(_req(t, "pos", path), f"{path}.pos")
        in_grid(pos, f"{path}.pos")
        eye = _number(_req(t, "eye_height", path), f"{path}.eye_height", lo=1e-6)
        rng = _number(_req(t, "range", path), f"{path}.range", lo=1e-6)
        sector = _number(_req(t, "sector_deg", path), f"{path}.sector_deg",
                         lo=1e-6, hi=360.0)
        facing = _number(_req(t, "facing_deg", path), f"{path}.facing_deg")
        threats.append(Threat(tid, pos, eye, rng, sector, facing))

    return Scenario(seed=seed, width=width, height=height,
                    workstations=workstations, walls=frozenset(walls),
                    workers=workers, visitor_pos=vpos, visitor_goal=vgoal,
                    visitor_move=vmove, threats=threats)


def load_scenario_file(path):
    with open(path, "r", encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise SchemaError(field="$", detail=f"invalid JSON: {exc}") from exc
    return load_scenario(data)
