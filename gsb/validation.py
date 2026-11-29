"""Structural validation for rule projects.

Unknown rule references inside movement instructions are valid data: they are
reported as ``unknown_rule`` conflicts during adjudication.  Structural
problems, dangling board/piece references, and malformed geometry are project
errors and abort with a stable business code plus a JSON-pointer location.
"""

from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from typing import Any

from .errors import ProjectError
from .generator import canonical_json


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require(condition: bool, code: str, location: str, message: str) -> None:
    if not condition:
        raise ProjectError(code, location, message)


def _check_pair(value: Any, code: str, location: str, label: str = "point") -> None:
    _require(
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(_is_number(v) for v in value),
        code,
        location,
        f"{label} must be [x, z] with finite numbers",
    )


def _check_triple(value: Any, code: str, location: str) -> None:
    _require(
        isinstance(value, (list, tuple))
        and len(value) == 3
        and all(_is_number(v) for v in value),
        code,
        location,
        "point must be [x, y, z] with finite numbers",
    )


def _validate_board(board: Any) -> tuple[set[str], dict[str, list[str]]]:
    _require(isinstance(board, dict), "GSB-E110", "/board", "board must be an object")
    cells = board.get("cells")
    _require(isinstance(cells, list) and len(cells) > 0, "GSB-E111", "/board/cells", "cells must be a non-empty array")
    cell_ids: set[str] = set()
    for i, cell in enumerate(cells):
        loc = f"/board/cells/{i}"
        _require(isinstance(cell, dict), "GSB-E111", loc, "cell must be an object")
        cell_id = cell.get("id")
        _require(isinstance(cell_id, str) and cell_id, "GSB-E111", f"{loc}/id", "cell id must be a non-empty string")
        _require(cell_id not in cell_ids, "GSB-E112", f"{loc}/id", f"duplicate cell id {cell_id!r}")
        cell_ids.add(cell_id)
        polygon = cell.get("polygon")
        _require(isinstance(polygon, list) and len(polygon) >= 3, "GSB-E113", f"{loc}/polygon", "polygon needs at least three vertices")
        for j, point in enumerate(polygon):
            _check_pair(point, "GSB-E113", f"{loc}/polygon/{j}", "polygon vertex")
        area = 0.0
        for j, point in enumerate(polygon):
            q = polygon[(j + 1) % len(polygon)]
            area += float(point[0]) * float(q[1]) - float(q[0]) * float(point[1])
        _require(abs(area) > 1e-12, "GSB-E114", f"{loc}/polygon", "polygon area must be non-zero")
        if "centroid" in cell:
            _check_pair(cell["centroid"], "GSB-E115", f"{loc}/centroid")
        if "area" in cell:
            _require(_is_number(cell["area"]) and cell["area"] >= 0, "GSB-E116", f"{loc}/area", "area must be non-negative")

    adjacency = board.get("adjacency")
    _require(isinstance(adjacency, dict), "GSB-E117", "/board/adjacency", "adjacency must be an object")
    edge_set: set[tuple[str, str]] = set()
    for cell_id in cell_ids:
        _require(cell_id in adjacency, "GSB-E117", f"/board/adjacency/{cell_id}", "missing adjacency entry")
        neighbors = adjacency[cell_id]
        _require(isinstance(neighbors, list), "GSB-E118", f"/board/adjacency/{cell_id}", "neighbors must be an array")
        for j, neighbor in enumerate(neighbors):
            loc = f"/board/adjacency/{cell_id}/{j}"
            _require(isinstance(neighbor, str), "GSB-E118", loc, "neighbor id must be a string")
            _require(neighbor in cell_ids, "GSB-E119", loc, f"unknown neighbor cell {neighbor!r}")
            _require(neighbor != cell_id, "GSB-E119", loc, "cell cannot be adjacent to itself")
            edge_set.add((cell_id, neighbor))
    for cell_id, neighbor in edge_set:
        _require(
            cell_id in adjacency.get(neighbor, []),
            "GSB-E119",
            f"/board/adjacency/{neighbor}",
            f"adjacency is not symmetric for {cell_id!r} and {neighbor!r}",
        )
    if "bounds" in board:
        bounds = board["bounds"]
        _require(isinstance(bounds, dict), "GSB-E120", "/board/bounds", "bounds must be an object")
        _check_pair(bounds.get("min"), "GSB-E120", "/board/bounds/min")
        _check_pair(bounds.get("max"), "GSB-E120", "/board/bounds/max")
    return cell_ids, {str(k): list(v) for k, v in adjacency.items()}


def _validate_pieces(pieces: Any) -> set[str]:
    _require(isinstance(pieces, list) and len(pieces) > 0, "GSB-E121", "/pieces", "pieces must be a non-empty array")
    ids: set[str] = set()
    for i, piece in enumerate(pieces):
        loc = f"/pieces/{i}"
        _require(isinstance(piece, dict), "GSB-E121", loc, "piece must be an object")
        piece_id = piece.get("id")
        _require(isinstance(piece_id, str) and piece_id, "GSB-E121", f"{loc}/id", "piece id must be a non-empty string")
        _require(piece_id not in ids, "GSB-E121", f"{loc}/id", f"duplicate piece id {piece_id!r}")
        ids.add(piece_id)
        spheres = piece.get("spheres")
        _require(isinstance(spheres, list) and len(spheres) > 0, "GSB-E122", f"{loc}/spheres", "spheres must be non-empty")
        for j, sphere in enumerate(spheres):
            sloc = f"{loc}/spheres/{j}"
            _require(isinstance(sphere, dict), "GSB-E122", sloc, "sphere must be an object")
            _check_triple(sphere.get("center"), "GSB-E122", f"{sloc}/center")
            radius = sphere.get("radius")
            _require(_is_number(radius) and radius > 0, "GSB-E123", f"{sloc}/radius", "radius must be positive")
        if "mesh_step" in piece:
            step = piece["mesh_step"]
            _require(_is_number(step) and step > 0, "GSB-E124", f"{loc}/mesh_step", "mesh_step must be positive")
    return ids


def _validate_rules(rules: Any) -> set[str]:
    _require(isinstance(rules, list), "GSB-E130", "/rules", "rules must be an array")
    ids: set[str] = set()
    for i, rule in enumerate(rules):
        loc = f"/rules/{i}"
        _require(isinstance(rule, dict), "GSB-E130", loc, "rule card must be an object")
        card_id = rule.get("id")
        _require(isinstance(card_id, str) and card_id, "GSB-E130", f"{loc}/id", "rule id must be a non-empty string")
        _require(card_id not in ids, "GSB-E131", f"{loc}/id", f"duplicate rule id {card_id!r}")
        ids.add(card_id)
        _require(_is_number(rule.get("priority")), "GSB-E131", f"{loc}/priority", "priority must be a finite number")
        trigger = rule.get("trigger", {"all": []})
        _require(isinstance(trigger, (dict, list, bool)), "GSB-E132", f"{loc}/trigger", "trigger must be an object, array or boolean")
        effects = rule.get("effects", {})
        _require(isinstance(effects, dict), "GSB-E133", f"{loc}/effects", "effects must be an object")
        if "allow" in effects:
            _require(isinstance(effects["allow"], bool), "GSB-E133", f"{loc}/effects/allow", "allow must be boolean")
        for key in ("conflicts", "suppresses", "depends_on"):
            if key in rule:
                _require(isinstance(rule[key], list), "GSB-E132", f"{loc}/{key}", f"{key} must be an array")
                for j, ref in enumerate(rule[key]):
                    _require(isinstance(ref, str), "GSB-E132", f"{loc}/{key}/{j}", f"{key} entries must be strings")
    for i, rule in enumerate(rules):
        loc = f"/rules/{i}"
        for key in ("conflicts", "suppresses", "depends_on"):
            for j, ref in enumerate(rule.get(key, [])):
                _require(ref in ids, "GSB-E132", f"{loc}/{key}/{j}", f"unknown rule reference {ref!r}")
    return ids


def _validate_state(state: Any, piece_ids: set[str], cell_ids: set[str]) -> None:
    _require(isinstance(state, dict), "GSB-E140", "/initial_state", "initial_state must be an object")
    for piece_id in piece_ids:
        _require(piece_id in state, "GSB-E140", f"/initial_state/{piece_id}", "missing initial state for piece")
    for piece_id, entry in state.items():
        loc = f"/initial_state/{piece_id}"
        _require(piece_id in piece_ids, "GSB-E140", loc, f"unknown piece {piece_id!r}")
        _require(isinstance(entry, dict), "GSB-E140", loc, "piece state must be an object")
        cell_id = entry.get("cell_id")
        _require(isinstance(cell_id, str) and cell_id in cell_ids, "GSB-E141", f"{loc}/cell_id", "cell_id must reference a board cell")
        _check_pair(entry.get("point"), "GSB-E141", f"{loc}/point")


def _validate_moves(moves: Any, max_turns: int, piece_ids: set[str], cell_ids: set[str]) -> None:
    _require(isinstance(moves, list), "GSB-E142", "/moves", "moves must be an array")
    seen: set[tuple[int, int]] = set()
    counters: dict[int, int] = defaultdict(int)
    for i, move in enumerate(moves):
        loc = f"/moves/{i}"
        _require(isinstance(move, dict), "GSB-E142", loc, "move must be an object")
        turn = move.get("turn")
        _require(isinstance(turn, int) and not isinstance(turn, bool) and 1 <= turn <= max_turns, "GSB-E143", f"{loc}/turn", "turn is outside 1..max_turns")
        index = move.get("index", counters[turn])
        _require(isinstance(index, int) and not isinstance(index, bool) and index >= 0, "GSB-E143", f"{loc}/index", "index must be a non-negative integer")
        counters[turn] = max(counters[turn], index + 1)
        _require((turn, index) not in seen, "GSB-E143", f"{loc}/index", "duplicate move index within turn")
        seen.add((turn, index))
        piece = move.get("piece")
        _require(isinstance(piece, str) and piece in piece_ids, "GSB-E144", f"{loc}/piece", "unknown piece reference")
        from_cell = move.get("from_cell")
        if from_cell is not None:
            _require(isinstance(from_cell, str) and from_cell in cell_ids, "GSB-E144", f"{loc}/from_cell", "unknown from_cell")
        to_cell = move.get("to_cell")
        if to_cell is not None:
            _require(isinstance(to_cell, str), "GSB-E144", f"{loc}/to_cell", "to_cell must be a string or null")
        if move.get("landing") is not None:
            _check_pair(move["landing"], "GSB-E145", f"{loc}/landing")
        _require(
            move.get("landing") is not None or (isinstance(to_cell, str) and to_cell in cell_ids),
            "GSB-E145",
            loc,
            "move needs landing coordinates or a known to_cell",
        )
        rule_ref = move.get("rule")
        if rule_ref is not None:
            _require(isinstance(rule_ref, str), "GSB-E146", f"{loc}/rule", "rule reference must be a string")
        kind = move.get("kind", "move")
        _require(isinstance(kind, str), "GSB-E146", f"{loc}/kind", "kind must be a string")

def _validate_placement(config: Any) -> None:
    if config is None:
        return
    _require(isinstance(config, dict), "GSB-E147", "/placement", "placement must be an object")
    if "overlap_threshold" in config:
        value = config["overlap_threshold"]
        _require(_is_number(value) and 0 <= value <= 1, "GSB-E147", "/placement/overlap_threshold", "threshold must be in [0,1]")
    if "minimum_support_area" in config:
        value = config["minimum_support_area"]
        _require(_is_number(value) and value >= 0, "GSB-E147", "/placement/minimum_support_area", "support area must be non-negative")


def validate_project(project: Any, *, verify_summary: bool = True) -> None:
    _require(isinstance(project, dict), "GSB-E100", "/", "project root must be an object")
    if "schema_version" in project:
        _require(project["schema_version"] == "1.0", "GSB-E101", "/schema_version", "unsupported schema_version")
    max_turns = project.get("max_turns")
    _require(isinstance(max_turns, int) and not isinstance(max_turns, bool) and max_turns >= 1, "GSB-E102", "/max_turns", "max_turns must be a positive integer")
    cell_ids, _ = _validate_board(project.get("board"))
    piece_ids = _validate_pieces(project.get("pieces"))
    _validate_rules(project.get("rules", []))
    _validate_state(project.get("initial_state"), piece_ids, cell_ids)
    _validate_moves(project.get("moves"), max_turns, piece_ids, cell_ids)
    _validate_placement(project.get("placement"))
    if "modifications" in project:
        _require(isinstance(project["modifications"], list), "GSB-E148", "/modifications", "modifications must be an array")
    if verify_summary and isinstance(project.get("summary"), str):
        payload = dict(project)
        payload.pop("summary", None)
        expected = "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
        _require(project["summary"] == expected, "GSB-E160", "/summary", "project summary does not match canonical content")
