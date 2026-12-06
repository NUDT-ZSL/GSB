"""Loading and schema validation for terrain, rules and trajectory files.

Every structural/constraint failure raises :class:`SchemaError` with
``code="E_SCHEMA"`` and populated ``object_id`` / ``field`` so the technician
can locate the offending object and field.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

from .errors import SchemaError
from .spatial import (
    CODE_TO_TERRAIN,
    SpatialGrid,
    is_real_int,
)

TERRAIN_SCHEMA = "orient-terrain"
RULES_SCHEMA = "orient-rules"
TRACKS_SCHEMA = "orient-tracks"

SUPPORTED_RADIUS_BOUNDARY = {"include", "exclude"}
SUPPORTED_CELL_BOUNDARY = {"half_open_floor"}


def load_json_file(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise SchemaError(
            f"输入文件不存在: {path}", object_id=os.path.basename(path), field="path"
        ) from exc
    except json.JSONDecodeError as exc:
        raise SchemaError(
            f"JSON 解析失败: {exc.msg} at line {exc.lineno} col {exc.colno}",
            object_id=os.path.basename(path),
            field="json",
        ) from exc
    except OSError as exc:
        raise SchemaError(
            f"输入文件读取失败: {exc}", object_id=os.path.basename(path), field="path"
        ) from exc


def _require_dict(obj: Any, object_id: str, field: str = "$") -> dict:
    if not isinstance(obj, dict):
        raise SchemaError("期望 JSON 对象 (object)", object_id=object_id, field=field)
    return obj


def _require_int(value: Any, object_id: str, field: str, *, positive=False, nonneg=False):
    if not is_real_int(value):
        raise SchemaError(f"字段必须为整数, 实际为 {value!r}", object_id=object_id, field=field)
    if positive and value <= 0:
        raise SchemaError(f"字段必须为正整数, 实际为 {value}", object_id=object_id, field=field)
    if nonneg and value < 0:
        raise SchemaError(f"字段必须为非负整数, 实际为 {value}", object_id=object_id, field=field)
    return value


def parse_terrain(obj: Any) -> Tuple[SpatialGrid, dict]:
    """Validate terrain document and build an immutable :class:`SpatialGrid`."""
    doc = _require_dict(obj, "terrain")
    schema = doc.get("schema")
    if schema != TERRAIN_SCHEMA:
        raise SchemaError(
            f"schema 标识应为 {TERRAIN_SCHEMA!r}, 实际为 {schema!r}",
            object_id="terrain",
            field="schema",
        )

    rows = _require_int(doc.get("rows"), "terrain", "rows", positive=True)
    cols = _require_int(doc.get("cols"), "terrain", "cols", positive=True)

    grid = doc.get("grid")
    if not isinstance(grid, list):
        raise SchemaError("grid 必须为二维数组 (rows x cols)", "terrain", "grid")
    if len(grid) != rows:
        raise SchemaError(
            f"grid 行数 {len(grid)} 与 rows={rows} 不一致",
            object_id="terrain",
            field="grid",
        )

    codes: List[List[str]] = []
    for r, row in enumerate(grid):
        if not isinstance(row, list):
            raise SchemaError(f"第 {r} 行必须为数组", "terrain", f"grid[{r}]")
        if len(row) != cols:
            raise SchemaError(
                f"第 {r} 行长度 {len(row)} 与 cols={cols} 不一致",
                object_id="terrain",
                field=f"grid[{r}]",
            )
        parsed_row: List[str] = []
        for c, code in enumerate(row):
            if code not in CODE_TO_TERRAIN:
                raise SchemaError(
                    f"格 ({r},{c}) 通行属性代码 {code!r} 非法, 允许 P/O/R",
                    object_id="terrain",
                    field=f"grid[{r}][{c}]",
                )
            parsed_row.append(code)
        codes.append(parsed_row)

    zones_doc = doc.get("zones", [])
    if not isinstance(zones_doc, list):
        raise SchemaError("zones 必须为数组", object_id="terrain", field="zones")

    zone_of: Dict[Tuple[int, int], str] = {}
    zone_labels: Dict[str, str] = {}
    zones_meta: List[dict] = []
    seen_zone_ids = set()

    for zindex, zone in enumerate(zones_doc):
        zone = _require_dict(zone, f"zones[{zindex}]")
        zone_id = zone.get("zone_id")
        if not isinstance(zone_id, str) or not zone_id.strip():
            raise SchemaError(
                "禁入区编号 zone_id 必须为非空字符串",
                object_id=f"zones[{zindex}]",
                field="zone_id",
            )
        if zone_id in seen_zone_ids:
            raise SchemaError(
                f"禁入区编号重复: {zone_id}", object_id=zone_id, field="zone_id"
            )
        seen_zone_ids.add(zone_id)

        label = zone.get("label", zone_id)
        if not isinstance(label, str) or not label.strip():
            label = zone_id
        zone_labels[zone_id] = label

        clause_id = zone.get("clause_id")
        if clause_id is not None and (not isinstance(clause_id, str) or not clause_id.strip()):
            raise SchemaError(
                "clause_id 必须为非空字符串", object_id=zone_id, field="clause_id"
            )

        cells = zone.get("cells")
        if not isinstance(cells, list) or not cells:
            raise SchemaError(
                "禁入区分组 cells 必须为非空坐标数组", object_id=zone_id, field="cells"
            )

        zone_cells: List[List[int]] = []
        seen_cells = set()
        for cindex, cell in enumerate(cells):
            if not isinstance(cell, (list, tuple)) or len(cell) != 2:
                raise SchemaError(
                    f"格坐标必须为 [r,c] 二元数组, 实际 {cell!r}",
                    object_id=zone_id,
                    field=f"cells[{cindex}]",
                )
            r, c = cell[0], cell[1]
            _require_int(r, zone_id, f"cells[{cindex}][0]")
            _require_int(c, zone_id, f"cells[{cindex}][1]")
            if not (0 <= r < rows and 0 <= c < cols):
                raise SchemaError(
                    f"禁入区格坐标 ({r},{c}) 超出栅格范围 rows={rows} cols={cols}",
                    object_id=zone_id,
                    field=f"cells[{cindex}]",
                )
            if (r, c) in seen_cells:
                raise SchemaError(
                    f"禁入区 {zone_id} 内格 ({r},{c}) 重复分组",
                    object_id=zone_id,
                    field=f"cells[{cindex}]",
                )
            seen_cells.add((r, c))
            if codes[r][c] != "R":
                raise SchemaError(
                    f"禁入区 {zone_id} 声明的格 ({r},{c}) 地形代码为 {codes[r][c]}, 应为 R (禁入区)",
                    object_id=zone_id,
                    field=f"cells[{cindex}]",
                )
            if (r, c) in zone_of:
                raise SchemaError(
                    f"格 ({r},{c}) 同时属于禁入区 {zone_of[(r,c)]} 与 {zone_id}",
                    object_id=zone_id,
                    field=f"cells[{cindex}]",
                )
            zone_of[(r, c)] = zone_id
            zone_cells.append([r, c])

        zones_meta.append(
            {
                "zone_id": zone_id,
                "label": label,
                "clause_id": clause_id,
                "cells": zone_cells,
            }
        )

    for r in range(rows):
        for c in range(cols):
            if codes[r][c] == "R" and (r, c) not in zone_of:
                raise SchemaError(
                    f"格 ({r},{c}) 地形为禁入区 R 但未归入任何 zones 编号分组",
                    object_id="terrain",
                    field="zones",
                )

    grid = SpatialGrid(rows, cols, codes, zone_of, zone_labels)
    meta = {
        "rows": rows,
        "cols": cols,
        "zones": zones_meta,
        "cell_counts": {
            "passable": sum(row.count("P") for row in codes),
            "obstacle": sum(row.count("O") for row in codes),
            "restricted": sum(row.count("R") for row in codes),
        },
    }
    return grid, meta


def parse_rules(obj: Any, grid: Optional[SpatialGrid] = None) -> dict:
    """Validate rules document (clauses, checkpoints, order, radii, boundary)."""
    doc = _require_dict(obj, "rules")
    schema = doc.get("schema")
    if schema != RULES_SCHEMA:
        raise SchemaError(
            f"schema 标识应为 {RULES_SCHEMA!r}, 实际为 {schema!r}",
            object_id="rules",
            field="schema",
        )

    boundary = doc.get("boundary_rules", {})
    if boundary is None:
        boundary = {}
    if not isinstance(boundary, dict):
        raise SchemaError("boundary_rules 必须为对象", "rules", "boundary_rules")

    radius_boundary = boundary.get("radius_boundary", "include")
    if radius_boundary not in SUPPORTED_RADIUS_BOUNDARY:
        raise SchemaError(
            f"radius_boundary 仅支持 {sorted(SUPPORTED_RADIUS_BOUNDARY)}",
            object_id="rules",
            field="boundary_rules.radius_boundary",
        )
    cell_boundary = boundary.get("cell_boundary", "half_open_floor")
    if cell_boundary not in SUPPORTED_CELL_BOUNDARY:
        raise SchemaError(
            f"cell_boundary 仅支持 {sorted(SUPPORTED_CELL_BOUNDARY)}",
            object_id="rules",
            field="boundary_rules.cell_boundary",
        )
    min_inside = boundary.get("min_consecutive_inside", 2)
    _require_int(min_inside, "rules", "boundary_rules.min_consecutive_inside", positive=True)
    skip_band = boundary.get("skip_proximity_band", 2)
    _require_int(skip_band, "rules", "boundary_rules.skip_proximity_band", nonneg=True)

    clauses_doc = doc.get("clauses")
    if not isinstance(clauses_doc, list) or not clauses_doc:
        raise SchemaError("clauses 必须为非空数组", object_id="rules", field="clauses")

    clauses: Dict[str, dict] = {}
    for index, clause in enumerate(clauses_doc):
        clause = _require_dict(clause, f"clauses[{index}]")
        clause_id = clause.get("clause_id")
        if not isinstance(clause_id, str) or not clause_id.strip():
            raise SchemaError(
                "clause_id 必须为非空字符串",
                object_id=f"clauses[{index}]",
                field="clause_id",
            )
        if clause_id in clauses:
            raise SchemaError(f"规则条款编号重复: {clause_id}", clause_id, "clause_id")
        text = clause.get("text")
        if not isinstance(text, str) or not text.strip():
            raise SchemaError(
                "条款文本 text 必须为非空字符串", clause_id, "text"
            )
        clauses[clause_id] = {
            "clause_id": clause_id,
            "title": str(clause.get("title", clause_id)),
            "text": text.strip(),
        }

    cps_doc = doc.get("checkpoints")
    if not isinstance(cps_doc, list) or not cps_doc:
        raise SchemaError(
            "checkpoints 必须为非空数组", object_id="rules", field="checkpoints"
        )

    checkpoints: List[dict] = []
    seen_cp_ids = set()
    order_to_cp: Dict[int, str] = {}
    for index, cp in enumerate(cps_doc):
        cp = _require_dict(cp, f"checkpoints[{index}]")
        cp_id = cp.get("cp_id")
        if not isinstance(cp_id, str) or not cp_id.strip():
            raise SchemaError(
                "检查点编号 cp_id 必须为非空字符串",
                object_id=f"checkpoints[{index}]",
                field="cp_id",
            )
        if cp_id in seen_cp_ids:
            raise SchemaError(f"检查点编号重复: {cp_id}", cp_id, "cp_id")
        seen_cp_ids.add(cp_id)

        x = _require_int(cp.get("x"), cp_id, "x")
        y = _require_int(cp.get("y"), cp_id, "y")
        radius = _require_int(cp.get("radius"), cp_id, "radius", positive=True)
        order = _require_int(cp.get("order"), cp_id, "order", positive=True)

        if grid is not None:
            if not (0 <= x < grid.cols and 0 <= y < grid.rows):
                raise SchemaError(
                    f"检查点坐标 ({x},{y}) 超出栅格范围 x∈[0,{grid.cols - 1}] y∈[0,{grid.rows - 1}]",
                    object_id=cp_id,
                    field="x,y",
                )
            if grid.terrain_at_rc(y, x) == "restricted":
                raise SchemaError(
                    f"检查点坐标 ({x},{y}) 落在禁入区格 {grid.zone_at_rc(y, x)} 内, 规则矛盾",
                    object_id=cp_id,
                    field="x,y",
                )

        clause_id = cp.get("clause_id")
        if not isinstance(clause_id, str) or clause_id not in clauses:
            raise SchemaError(
                f"检查点引用的条款编号 {clause_id!r} 不存在于 clauses",
                object_id=cp_id,
                field="clause_id",
            )

        if order in order_to_cp:
            raise SchemaError(
                f"通过顺序编号 order={order} 重复: {order_to_cp[order]} 与 {cp_id}",
                object_id=cp_id,
                field="order",
            )
        order_to_cp[order] = cp_id

        checkpoints.append(
            {
                "cp_id": cp_id,
                "label": str(cp.get("label", cp_id)),
                "x": x,
                "y": y,
                "radius": radius,
                "order": order,
                "clause_id": clause_id,
            }
        )

    n_cp = len(checkpoints)
    expected_orders = set(range(1, n_cp + 1))
    actual_orders = set(order_to_cp)
    missing = sorted(expected_orders - actual_orders)
    extra = sorted(actual_orders - expected_orders)
    if missing or extra:
        details = []
        if missing:
            details.append(f"缺少顺序编号 {missing}")
        if extra:
            details.append(f"存在超出 1..{n_cp} 的顺序编号 {extra}")
        raise SchemaError(
            "检查点通过顺序编号必须为 1..N 且无重复无缺失; " + "; ".join(details),
            object_id="rules.checkpoints",
            field="order",
        )

    checkpoints.sort(key=lambda cp: cp["order"])
    required_order = [cp["cp_id"] for cp in checkpoints]

    declared_order = doc.get("required_order")
    if declared_order is not None:
        if not isinstance(declared_order, list) or [str(v) for v in declared_order] != required_order:
            raise SchemaError(
                f"required_order={declared_order!r} 与按 order 排序结果 {required_order!r} 不一致",
                object_id="rules",
                field="required_order",
            )

    return {
        "schema": RULES_SCHEMA,
        "boundary_rules": {
            "radius_boundary": radius_boundary,
            "cell_boundary": cell_boundary,
            "midpoint_boundary": "floor_side",
            "min_consecutive_inside": min_inside,
            "skip_proximity_band": skip_band,
        },
        "clauses": clauses,
        "checkpoints": checkpoints,
        "required_order": required_order,
    }


def parse_tracks(obj: Any) -> List[dict]:
    """Validate trajectory document and attach stable sample ids."""
    doc = _require_dict(obj, "tracks")
    schema = doc.get("schema")
    if schema != TRACKS_SCHEMA:
        raise SchemaError(
            f"schema 标识应为 {TRACKS_SCHEMA!r}, 实际为 {schema!r}",
            object_id="tracks",
            field="schema",
        )
    players_doc = doc.get("players")
    if not isinstance(players_doc, list) or not players_doc:
        raise SchemaError("players 必须为非空数组", object_id="tracks", field="players")

    players: List[dict] = []
    seen_pids = set()
    for pindex, player in enumerate(players_doc):
        player = _require_dict(player, f"players[{pindex}]")
        pid = player.get("player_id")
        if not isinstance(pid, str) or not pid.strip():
            raise SchemaError(
                "选手编号 player_id 必须为非空字符串",
                object_id=f"players[{pindex}]",
                field="player_id",
            )
        if pid in seen_pids:
            raise SchemaError(f"选手编号重复: {pid}", pid, "player_id")
        seen_pids.add(pid)

        points_doc = player.get("points")
        if not isinstance(points_doc, list) or not points_doc:
            raise SchemaError("轨迹 points 必须为非空数组", pid, "points")

        points: List[dict] = []
        seen_sids = set()
        for i, point in enumerate(points_doc):
            point = _require_dict(point, f"{pid}.points[{i}]")
            t = point.get("t")
            x = point.get("x")
            y = point.get("y")
            if isinstance(t, bool) or not isinstance(t, (int, float)):
                raise SchemaError(
                    f"时间戳 t 必须为数值, 实际 {t!r}", pid, f"points[{i}].t"
                )
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                raise SchemaError(
                    f"坐标 x 必须为数值, 实际 {x!r}", pid, f"points[{i}].x"
                )
            if isinstance(y, bool) or not isinstance(y, (int, float)):
                raise SchemaError(
                    f"坐标 y 必须为数值, 实际 {y!r}", pid, f"points[{i}].y"
                )
            sid = point.get("sid")
            if sid is None:
                sid = f"{pid}-S{i:04d}"
            if not isinstance(sid, str) or not sid.strip():
                raise SchemaError("采样点 sid 必须为非空字符串", pid, f"points[{i}].sid")
            if sid in seen_sids:
                raise SchemaError(f"采样点 sid 重复: {sid}", pid, f"points[{i}].sid")
            seen_sids.add(sid)
            points.append({"sid": sid, "t": t, "x": x, "y": y})

        players.append(
            {
                "player_id": pid,
                "label": str(player.get("label", pid)),
                "points": points,
            }
        )
    return players


def load_bundle(data_dir: str) -> dict:
    """Load the three generated input files from ``data_dir``."""
    terrain_obj = load_json_file(os.path.join(data_dir, "terrain.json"))
    rules_obj = load_json_file(os.path.join(data_dir, "rules.json"))
    tracks_obj = load_json_file(os.path.join(data_dir, "tracks.json"))
    grid, terrain_meta = parse_terrain(terrain_obj)
    rules = parse_rules(rules_obj, grid=grid)
    players = parse_tracks(tracks_obj)

    zone_clause_ids = {z["clause_id"] for z in terrain_meta["zones"] if z["clause_id"]}
    for clause_id in zone_clause_ids:
        if clause_id not in rules["clauses"]:
            raise SchemaError(
                f"地形禁入区引用的条款编号 {clause_id!r} 不存在于 rules.clauses",
                object_id="terrain.zones",
                field="clause_id",
            )

    return {
        "data_dir": data_dir,
        "terrain_obj": terrain_obj,
        "rules_obj": rules_obj,
        "tracks_obj": tracks_obj,
        "grid": grid,
        "terrain_meta": terrain_meta,
        "rules": rules,
        "players": players,
    }
