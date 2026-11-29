"""Deterministic fixed-seed rules-project generator."""

from __future__ import annotations

import hashlib
import json
import random
from typing import Any

from .geometry import polygon_area, polygon_centroid


GENERATOR_VERSION = "gsb-generator-1.0"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash_project(project: dict) -> str:
    payload = dict(project)
    payload.pop("summary", None)
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def project_summary(project: dict) -> dict:
    board = project.get("board", {})
    cells = board.get("cells", []) if isinstance(board, dict) else []
    adjacency = board.get("adjacency", {}) if isinstance(board, dict) else {}
    pieces = project.get("pieces", [])
    rules = project.get("rules", [])
    moves = project.get("moves", [])
    return {
        "generator_version": project.get("generator_version", GENERATOR_VERSION),
        "seed": project.get("seed"),
        "summary": project.get("summary", _hash_project(project)),
        "board": {
            "cell_count": len(cells),
            "edge_count": sum(len(v) for v in adjacency.values()) // 2
            if isinstance(adjacency, dict)
            else 0,
        },
        "piece_count": len(pieces),
        "sphere_count": sum(len(p.get("spheres", [])) for p in pieces if isinstance(p, dict)),
        "rule_count": len(rules),
        "turn_limit": project.get("max_turns"),
        "move_count": len(moves),
        "modification_count": len(project.get("modifications", [])),
        "features": project.get("features", {}),
    }


def _build_board(seed: int, rows: int = 6, cols: int = 6) -> dict:
    rng = random.Random(seed * 1009 + 17)
    dx = 2.4
    dz = 2.2
    jitter = 0.26
    nodes: list[list[tuple[float, float]]] = []
    for r in range(rows + 1):
        row: list[tuple[float, float]] = []
        for c in range(cols + 1):
            jx = rng.uniform(-jitter, jitter) if 0 < c < cols else 0.0
            jz = rng.uniform(-jitter, jitter) if 0 < r < rows else 0.0
            row.append((round(c * dx + jx, 6), round(r * dz + jz, 6)))
        nodes.append(row)

    cells: list[dict] = []
    id_grid: list[list[str]] = []
    for r in range(rows):
        id_row: list[str] = []
        for c in range(cols):
            cell_id = f"C{r:02d}{c:02d}"
            id_row.append(cell_id)
            poly = [
                list(nodes[r][c]),
                list(nodes[r][c + 1]),
                list(nodes[r + 1][c + 1]),
                list(nodes[r + 1][c]),
            ]
            cells.append(
                {
                    "id": cell_id,
                    "polygon": poly,
                    "centroid": list(polygon_centroid(poly)),
                    "area": round(polygon_area(poly), 6),
                }
            )
        id_grid.append(id_row)

    adjacency: dict[str, list[str]] = {}
    for r in range(rows):
        for c in range(cols):
            cell_id = id_grid[r][c]
            neighbors: list[str] = []
            if c > 0:
                neighbors.append(id_grid[r][c - 1])
            if c + 1 < cols:
                neighbors.append(id_grid[r][c + 1])
            if r > 0:
                neighbors.append(id_grid[r - 1][c])
            if r + 1 < rows:
                neighbors.append(id_grid[r + 1][c])
            adjacency[cell_id] = neighbors

    xs = [p[0] for row in nodes for p in row]
    zs = [p[1] for row in nodes for p in row]
    return {
        "rows": rows,
        "cols": cols,
        "plane": "xz",
        "bounds": {"min": [min(xs), min(zs)], "max": [max(xs), max(zs)]},
        "cells": cells,
        "adjacency": adjacency,
    }


def _pieces() -> list[dict]:
    return [
        {
            "id": "P1",
            "name": "三球蟹",
            "mesh_step": 0.14,
            "spheres": [
                {"center": [0.0, 0.75, 0.0], "radius": 0.70},
                {"center": [0.95, 0.75, 0.0], "radius": 0.55},
                {"center": [-0.85, 0.80, 0.15], "radius": 0.48},
            ],
        },
        {
            "id": "P2",
            "name": "长身虫",
            "mesh_step": 0.14,
            "spheres": [
                {"center": [-0.80, 0.55, 0.0], "radius": 0.50},
                {"center": [0.0, 0.60, 0.0], "radius": 0.60},
                {"center": [0.75, 0.55, 0.08], "radius": 0.45},
            ],
        },
        {
            "id": "P3",
            "name": "斜角灵",
            "mesh_step": 0.14,
            "spheres": [
                {"center": [-0.75, 0.55, 0.0], "radius": 0.48},
                {"center": [0.0, 0.62, 0.0], "radius": 0.62},
                {"center": [0.85, 0.55, 0.15], "radius": 0.43},
            ],
        },
    ]


def _rule(
    card_id: str,
    priority: int,
    trigger: dict,
    *,
    allow: bool = True,
    conflicts: list[str] | None = None,
    suppresses: list[str] | None = None,
    reason: str = "",
) -> dict:
    card = {
        "id": card_id,
        "priority": priority,
        "trigger": trigger,
        "effects": {"allow": allow},
        "conflicts": conflicts or [],
        "suppresses": suppresses or [],
        "depends_on": [],
    }
    if reason:
        card["effects"]["reason"] = reason
    return card


def _match_turn(turn: int) -> dict:
    return {"field": "turn", "op": "eq", "value": turn}


def _rules() -> list[dict]:
    return [
        _rule("R_BASE", 90, {"all": []}, reason="基础走位规则"),
        _rule("R_PRIO_HIGH", 50, {"all": [_match_turn(2)]}),
        _rule(
            "R_PRIO_B",
            20,
            {"all": [_match_turn(2)]},
            conflicts=["R_PRIO_HIGH"],
        ),
        _rule(
            "R_PRIO_C",
            20,
            {"all": [_match_turn(2)]},
            conflicts=["R_PRIO_HIGH"],
        ),
        _rule("R_T4", 11, {"all": [_match_turn(4)]}),
        _rule("R_T4_PEER", 12, {"all": [_match_turn(4)]}),
        _rule("R_T8", 11, {"all": [_match_turn(8)]}),
        _rule("R_T8_PEER", 12, {"all": [_match_turn(8)]}),
        _rule(
            "R_DENY",
            30,
            {
                "all": [
                    _match_turn(5),
                    {"field": "piece", "op": "eq", "value": "P2"},
                ]
            },
            allow=False,
            reason="第 5 回合禁止 P2 继续前进",
        ),
        _rule("R_CYC_A", 12, {"all": [_match_turn(7)]}, suppresses=["R_CYC_B"]),
        _rule("R_CYC_B", 11, {"all": [_match_turn(7)]}, suppresses=["R_CYC_C"]),
        _rule("R_CYC_C", 10, {"all": [_match_turn(7)]}, suppresses=["R_CYC_A"]),
    ]


def _centroid(cells: dict[str, dict], cell_id: str) -> list[float]:
    return list(cells[cell_id]["centroid"])


def _shared_edge_offset_point(
    cells: dict[str, dict], target_id: str, neighbor_id: str, margin: float = 0.18
) -> list[float]:
    target = cells[target_id]
    neighbor = cells[neighbor_id]
    target_keys = {
        (round(float(p[0]), 6), round(float(p[1]), 6)) for p in target["polygon"]
    }
    neighbor_keys = {
        (round(float(p[0]), 6), round(float(p[1]), 6)) for p in neighbor["polygon"]
    }
    shared = sorted(target_keys & neighbor_keys)
    if len(shared) != 2:
        raise AssertionError(f"{target_id} and {neighbor_id} do not share one edge")
    edge_mid = [
        (shared[0][0] + shared[1][0]) / 2.0,
        (shared[0][1] + shared[1][1]) / 2.0,
    ]
    center = target["centroid"]
    vx = float(center[0]) - edge_mid[0]
    vz = float(center[1]) - edge_mid[1]
    norm = (vx * vx + vz * vz) ** 0.5
    if norm <= 1e-12:
        return edge_mid
    return [edge_mid[0] + vx / norm * margin, edge_mid[1] + vz / norm * margin]


def _move(
    turn: int,
    piece: str,
    from_cell: str,
    to_cell: str | None,
    landing: list[float],
    *,
    rule: str = "R_BASE",
    kind: str = "move",
    sample: str = "",
) -> dict:
    move = {
        "turn": turn,
        "index": 0,
        "piece": piece,
        "from_cell": from_cell,
        "to_cell": to_cell,
        "landing": [round(float(landing[0]), 6), round(float(landing[1]), 6)],
        "rule": rule,
        "kind": kind,
    }
    if sample:
        move["sample"] = sample
    return move


def _moves(board: dict) -> list[dict]:
    cells = {c["id"]: c for c in board["cells"]}
    adjacency = board["adjacency"]
    moves: list[dict] = []

    def normal(turn: int, piece: str, from_cell: str, to_cell: str, **kwargs) -> dict:
        if to_cell not in adjacency[from_cell]:
            raise AssertionError(f"generator path is not adjacent: {from_cell}->{to_cell}")
        return _move(turn, piece, from_cell, to_cell, _centroid(cells, to_cell), **kwargs)

    moves.append(normal(1, "P1", "C0101", "C0102", sample="legal"))
    moves.append(normal(2, "P2", "C0202", "C0203", sample="priority_overlap"))

    # Just inside the shared edge with C0303, so the AABB slices both cells
    # while the landing point remains unambiguously inside C0304.
    overlap_point = _shared_edge_offset_point(cells, "C0304", "C0303", margin=0.18)
    moves.append(
        _move(
            3,
            "P3",
            "C0303",
            "C0304",
            overlap_point,
            sample="cell_overlap",
        )
    )

    outside = [board["bounds"]["min"][0] - 2.2, (board["bounds"]["min"][1] + board["bounds"]["max"][1]) / 2]
    moves.append(_move(4, "P1", "C0102", None, outside, sample="floating_boundary"))
    moves.append(normal(5, "P2", "C0203", "C0204", sample="rule_denied"))
    moves.append(normal(6, "P3", "C0304", "C0305", rule="R_UNKNOWN_42", sample="unknown_rule"))
    moves.append(normal(7, "P1", "C0102", "C0103", sample="trigger_cycle"))
    moves.append(normal(8, "P2", "C0203", "C0204", sample="legal_after_denial"))
    moves.append(normal(9, "P2", "C0204", "C0205", sample="legal"))
    moves.append(normal(10, "P3", "C0304", "C0305", sample="legal_after_unknown"))
    return moves


def generate_project(seed: int = 42) -> dict:
    """Generate the complete deterministic rule project for a seed."""
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise TypeError("seed must be an integer")
    board = _build_board(seed)
    cells = {c["id"]: c for c in board["cells"]}
    pieces = _pieces()
    rules = _rules()
    moves = _moves(board)
    initial_state = {
        "P1": {"cell_id": "C0101", "point": _centroid(cells, "C0101")},
        "P2": {"cell_id": "C0202", "point": _centroid(cells, "C0202")},
        "P3": {"cell_id": "C0303", "point": _centroid(cells, "C0303")},
    }
    project = {
        "schema_version": "1.0",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "title": "GSB 固定种子规则工程",
        "max_turns": 10,
        "board": board,
        "pieces": pieces,
        "rules": rules,
        "initial_state": initial_state,
        "moves": moves,
        "placement": {
            "overlap_threshold": 0.10,
            "minimum_support_area": 1e-9,
            "neighborhood": "closed anchor cell plus adjacency",
        },
        "modifications": [
            {
                "type": "rule",
                "id": "R_T4",
                "changes": {"priority": 13},
                "reason": "设计者调整第 4 回合卡片的相对优先级",
            },
            {
                "type": "rule",
                "id": "R_T8",
                "changes": {"priority": 13},
                "reason": "设计者调整第 8 回合卡片的相对优先级",
            },
        ],
        "features": {
            "priority_overlap_turn": 2,
            "cell_overlap_turn": 3,
            "floating_boundary_turn": 4,
            "rule_denied_turn": 5,
            "unknown_rule_turn": 6,
            "trigger_cycle_turn": 7,
            "intended_modified_turns": [4, 8],
        },
    }
    project["summary"] = _hash_project(project)
    return project


def write_project(project: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(project, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
