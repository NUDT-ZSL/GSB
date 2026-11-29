"""Turn-by-turn adjudication and placement review."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass

from .adjudication import adjudicate, matches_trigger
from .errors import ReviewError
from .geometry import (
    bbox_of_polygons,
    point_in_polygon,
    polygon_area,
    polygon_rectangle_intersection_area,
)
from .mesh import build_piece_mesh


EPS = 1e-9


@dataclass
class Board:
    cells: list[dict]
    cell_by_id: dict[str, dict]
    adjacency: dict[str, list[str]]
    bounds: tuple[float, float, float, float]

    @classmethod
    def from_project(cls, project: dict) -> "Board":
        cells = [dict(cell) for cell in project["board"]["cells"]]
        cell_by_id = {cell["id"]: cell for cell in cells}
        adjacency = {str(k): list(v) for k, v in project["board"]["adjacency"].items()}
        bounds = bbox_of_polygons([cell["polygon"] for cell in cells])
        return cls(cells=cells, cell_by_id=cell_by_id, adjacency=adjacency, bounds=bounds)

    def containing_cell(self, point: tuple[float, float]) -> str | None:
        candidates = [
            cell["id"]
            for cell in self.cells
            if point_in_polygon(point, cell["polygon"])
        ]
        if not candidates:
            return None
        # Deterministic boundary tie-break: the cell whose centroid is nearest.
        def distance(cell_id: str) -> tuple[float, str]:
            centroid = self.cell_by_id[cell_id].get("centroid")
            if not centroid:
                poly = self.cell_by_id[cell_id]["polygon"]
                cx = sum(float(p[0]) for p in poly) / len(poly)
                cz = sum(float(p[1]) for p in poly) / len(poly)
            else:
                cx, cz = float(centroid[0]), float(centroid[1])
            return (math.hypot(point[0] - cx, point[1] - cz), cell_id)

        return min(candidates, key=distance)

    def closed_neighborhood(self, cell_id: str | None) -> list[str]:
        if cell_id is None:
            return [cell["id"] for cell in self.cells]
        return [cell_id] + list(self.adjacency.get(cell_id, []))


class ReviewEngine:
    def __init__(self, project: dict, *, meshes: dict[str, dict] | None = None):
        self.project = project
        self.board = Board.from_project(project)
        self.pieces = {piece["id"]: piece for piece in project["pieces"]}
        self.rules = list(project.get("rules", []))
        self.rule_by_id = {rule["id"]: rule for rule in self.rules}
        self.max_turns = int(project["max_turns"])
        self.moves_by_turn: dict[int, list[dict]] = {t: [] for t in range(1, self.max_turns + 1)}
        for move in project.get("moves", []):
            self.moves_by_turn[int(move["turn"])].append(move)
        for turn in self.moves_by_turn:
            self.moves_by_turn[turn].sort(key=lambda m: int(m.get("index", 0)))
        self.placement_config = project.get("placement", {})
        self.overlap_threshold = float(self.placement_config.get("overlap_threshold", 0.10))
        self.minimum_support_area = float(self.placement_config.get("minimum_support_area", 1e-9))
        if meshes is None:
            self.meshes = {}
            for piece in project["pieces"]:
                self.meshes[piece["id"]] = build_piece_mesh(piece, f"/pieces/{piece['id']}")
        else:
            self.meshes = meshes
        self._footprints = {
            piece_id: (
                float(mesh["aabb"]["min"][0]),
                float(mesh["aabb"]["min"][2]),
                float(mesh["aabb"]["max"][0]),
                float(mesh["aabb"]["max"][2]),
            )
            for piece_id, mesh in self.meshes.items()
        }

    def initial_state(self) -> dict:
        return copy.deepcopy(self.project["initial_state"])

    def turn_numbers(self) -> list[int]:
        return list(range(1, self.max_turns + 1))

    def _landing_for_move(self, move: dict) -> tuple[float, float] | None:
        landing = move.get("landing")
        if landing is not None:
            return float(landing[0]), float(landing[1])
        to_cell = move.get("to_cell")
        if isinstance(to_cell, str) and to_cell in self.board.cell_by_id:
            centroid = self.board.cell_by_id[to_cell].get("centroid")
            if centroid is None:
                poly = self.board.cell_by_id[to_cell]["polygon"]
                cx = sum(float(p[0]) for p in poly) / len(poly)
                cz = sum(float(p[1]) for p in poly) / len(poly)
                return cx, cz
            return float(centroid[0]), float(centroid[1])
        return None

    def _triggered_cards(self, context: dict) -> list[dict]:
        triggered: list[dict] = []
        for index, card in enumerate(self.rules):
            if card.get("enabled", True) is False:
                continue
            try:
                matched = matches_trigger(card.get("trigger", {"all": []}), context)
            except ValueError as exc:
                raise ReviewError(
                    "GSB-E200",
                    f"/rules/{index}/trigger",
                    f"{card.get('id')}: {exc}",
                ) from None
            if matched:
                triggered.append(card)
        return triggered

    def _placement(self, piece_id: str, landing: tuple[float, float]) -> dict:
        local_minx, local_minz, local_maxx, local_maxz = self._footprints[piece_id]
        rect = (
            landing[0] + local_minx,
            landing[1] + local_minz,
            landing[0] + local_maxx,
            landing[1] + local_maxz,
        )
        footprint_area = max((rect[2] - rect[0]) * (rect[3] - rect[1]), EPS)
        anchor_cell = self.board.containing_cell(landing)
        support_cells = set(self.board.closed_neighborhood(anchor_cell))
        cells: list[dict] = []
        support_area = 0.0
        neighbor_area = 0.0
        overlap_cells: list[str] = []
        for cell_id in sorted(self.board.cell_by_id):
            polygon = self.board.cell_by_id[cell_id]["polygon"]
            area = polygon_rectangle_intersection_area(polygon, rect)
            ratio = area / footprint_area
            cell_area = max(polygon_area(polygon), EPS)
            is_anchor = cell_id == anchor_cell
            overlap = (not is_anchor) and ratio > self.overlap_threshold
            if area > self.minimum_support_area or is_anchor or cell_id in support_cells:
                cells.append(
                    {
                        "cell_id": cell_id,
                        "intersection_area": float(area),
                        "overlap_ratio": float(ratio),
                        "cell_coverage_ratio": float(area / cell_area),
                        "is_anchor": is_anchor,
                        "overlap": bool(overlap),
                    }
                )
            if cell_id in support_cells:
                support_area += area
            if anchor_cell is not None and cell_id in self.board.adjacency.get(anchor_cell, []):
                neighbor_area += area
            if overlap:
                overlap_cells.append(cell_id)

        floating = support_area <= self.minimum_support_area
        return {
            "anchor_point": [float(landing[0]), float(landing[1])],
            "anchor_cell": anchor_cell,
            "footprint_aabb": [float(v) for v in rect],
            "footprint_area": float(footprint_area),
            "support_area": float(support_area),
            "adjacent_intersection_area": float(neighbor_area),
            "adjacent_intersection_zero": bool(neighbor_area <= self.minimum_support_area),
            "overlap": bool(overlap_cells),
            "overlap_cells": sorted(overlap_cells),
            "floating": bool(floating),
            "cells": cells,
            "threshold": self.overlap_threshold,
        }

    def _conflict(
        self,
        turn: int,
        move: dict,
        category: str,
        code: str,
        attribution: str,
        detail: str,
    ) -> dict:
        conflict = {
            "turn": turn,
            "move_index": int(move.get("index", 0)),
            "piece_id": move.get("piece"),
            "category": category,
            "code": code,
            "attribution": attribution,
            "detail": detail,
        }
        if category == "unknown_rule":
            conflict["unknown_rule_ref"] = move.get("rule")
            conflict["rule_ref"] = move.get("rule")
        return conflict

    def run_turn(self, turn: int, state_before: dict) -> dict:
        state = copy.deepcopy(state_before)
        move_reports: list[dict] = []
        conflicts: list[dict] = []
        turn_placement_entries: list[dict] = []

        for move in self.moves_by_turn.get(turn, []):
            piece_id = move["piece"]
            piece_state = state.get(piece_id, {})
            current_cell = piece_state.get("cell_id")
            rule_ref = move.get("rule")
            landing = self._landing_for_move(move)
            actual_cell = self.board.containing_cell(landing) if landing is not None else None
            requested_to_cell = move.get("to_cell")
            target_known = (
                isinstance(requested_to_cell, str) and requested_to_cell in self.board.cell_by_id
            )

            context = {
                "turn": turn,
                "move_index": int(move.get("index", 0)),
                "piece": piece_id,
                "piece_id": piece_id,
                "from_cell": current_cell,
                "to_cell": actual_cell,
                "requested_to_cell": requested_to_cell,
                "landing": list(landing) if landing is not None else None,
                "kind": move.get("kind", "move"),
                "rule": rule_ref,
                "rule_ref": rule_ref,
                "state": state,
            }
            triggered = self._triggered_cards(context)
            adjudication = adjudicate(triggered)
            active_ids = [entry["card_id"] for entry in adjudication["active"]]
            active_cards = [self.rule_by_id[card_id] for card_id in active_ids]

            status = "legal"
            category = None
            code = None
            attribution = ""
            detail = ""

            if landing is None or actual_cell is None:
                status = "out_of_bounds"
                category = "out_of_bounds"
                code = "GSB-R001"
                attribution = "landing_point"
                if landing is None:
                    detail = "movement has neither landing coordinates nor a known target cell"
                else:
                    detail = f"landing point {list(landing)} is outside every board cell"
            elif isinstance(requested_to_cell, str) and not target_known:
                status = "out_of_bounds"
                category = "out_of_bounds"
                code = "GSB-R002"
                attribution = "to_cell"
                detail = f"target cell {requested_to_cell!r} does not exist on the board"
            elif move.get("from_cell") is not None and current_cell != move.get("from_cell"):
                status = "rule_disallowed"
                category = "rule_disallowed"
                code = "GSB-R012"
                attribution = "from_cell"
                detail = (
                    f"piece {piece_id} is at {current_cell!r}, not declared from_cell "
                    f"{move.get('from_cell')!r}"
                )
            elif rule_ref is not None and rule_ref not in self.rule_by_id:
                status = "unknown_rule"
                category = "unknown_rule"
                code = "GSB-R004"
                attribution = str(rule_ref)
                detail = f"movement references unknown rule {rule_ref!r}; reference preserved"
            elif not adjudication["resolved"]:
                status = "trigger_conflict"
                category = "trigger_conflict"
                code = "GSB-R003"
                cycle = adjudication.get("cycle", [])
                attribution = cycle[0] if cycle else "equal_priority"
                detail = (
                    f"cyclic suppression among {cycle}"
                    if cycle
                    else f"equal-priority conflict {adjudication.get('equal_priority_conflicts')}"
                )
            elif rule_ref is not None and rule_ref not in active_ids:
                status = "rule_disallowed"
                category = "rule_disallowed"
                code = "GSB-R005"
                suppressor = next(
                    (
                        item["by"]
                        for item in adjudication["suppressed"]
                        if item["card_id"] == rule_ref
                    ),
                    None,
                )
                attribution = suppressor or str(rule_ref)
                detail = f"referenced rule {rule_ref!r} was not in the adjudicated active set"
            else:
                denying = [card for card in active_cards if card.get("effects", {}).get("allow") is False]
                if denying:
                    status = "rule_disallowed"
                    category = "rule_disallowed"
                    code = "GSB-R006"
                    attribution = str(denying[0].get("id"))
                    detail = str(
                        denying[0].get("effects", {}).get(
                            "reason",
                            f"active rule {denying[0].get('id')} denies this movement",
                        )
                    )

            placement = self._placement(piece_id, landing) if landing is not None else None
            conflict = None
            if status != "legal":
                conflict = self._conflict(turn, move, str(category), str(code), attribution, detail)
                conflicts.append(conflict)

            if status == "legal":
                state[piece_id] = {
                    "cell_id": actual_cell,
                    "point": [float(landing[0]), float(landing[1])],
                }

            move_report = {
                "turn": turn,
                "move_index": int(move.get("index", 0)),
                "piece_id": piece_id,
                "rule_ref": rule_ref,
                "kind": move.get("kind", "move"),
                "from_cell": current_cell,
                "requested_to_cell": requested_to_cell,
                "requested_landing": list(landing) if landing is not None else None,
                "actual_landing": list(landing) if landing is not None else None,
                "actual_cell": actual_cell,
                "target_cell_match": bool(
                    requested_to_cell is None
                    or (target_known and requested_to_cell == actual_cell)
                ),
                "legal": status == "legal",
                "status": status,
                "state_changed": status == "legal",
                "triggered": adjudication["active"] if adjudication["resolved"] else [],
                "trigger_sequence": adjudication["active"] if adjudication["resolved"] else [],
                "triggered_order": adjudication["triggered_order"],
                "suppressed": adjudication["suppressed"],
                "suppressed_cards": [
                    item["card_id"] for item in adjudication["suppressed"]
                ],
                "adjudication": adjudication,
                "conflict": conflict,
                "placement": placement,
            }
            move_reports.append(move_report)
            if placement is not None:
                turn_placement_entries.append(
                    {
                        "turn": turn,
                        "move_index": move_report["move_index"],
                        "piece_id": piece_id,
                        "legal": move_report["legal"],
                        "status": status,
                        "actual_cell": actual_cell,
                        **placement,
                    }
                )

        turn_report = {
            "turn": turn,
            "legal": all(move["legal"] for move in move_reports),
            "state_before": copy.deepcopy(state_before),
            "state": copy.deepcopy(state),
            "moves": move_reports,
            "conflicts": conflicts,
            "placements": turn_placement_entries,
        }
        return turn_report

    def run_all(self) -> dict:
        state = self.initial_state()
        turns: list[dict] = []
        for turn in self.turn_numbers():
            report = self.run_turn(turn, state)
            turns.append(report)
            state = report["state"]
        conflicts = [
            conflict
            for turn_report in turns
            for conflict in turn_report["conflicts"]
        ]
        placements = [
            entry
            for turn_report in turns
            for entry in turn_report["placements"]
        ]
        overlap_entries = [p for p in placements if p["overlap"]]
        floating_entries = [p for p in placements if p["floating"]]
        placement_summary = {
            "move_count": len(placements),
            "overlap_count": len(overlap_entries),
            "floating_count": len(floating_entries),
            "overlap_turns": sorted({p["turn"] for p in overlap_entries}),
            "floating_turns": sorted({p["turn"] for p in floating_entries}),
            "conflict_cells": sorted(
                {cell for entry in overlap_entries for cell in entry["overlap_cells"]}
            ),
            "overlap_threshold": self.overlap_threshold,
        }
        mesh_stats = []
        for mesh in self.meshes.values():
            mesh_stats.append(
                {
                    "piece_id": mesh["piece_id"],
                    "vertex_count": mesh["vertex_count"],
                    "face_count": mesh["face_count"],
                    "aabb": mesh["aabb"],
                    "volume": mesh["volume"],
                    "union_volume": mesh["union_volume"],
                    "union_volume_method": mesh["union_volume_method"],
                    "volume_error": mesh["volume_error"],
                    "volume_tolerance": mesh["volume_tolerance"],
                    "volume_within_tolerance": mesh["volume_within_tolerance"],
                    "sampling_step": mesh["sampling_step"],
                    "sphere_count": mesh["sphere_count"],
                }
            )
        return {
            "turns": turns,
            "conflicts": conflicts,
            "placements": placements,
            "placement_summary": placement_summary,
            "meshes": list(self.meshes.values()),
            "mesh_stats": mesh_stats,
            "rule_ids": sorted(self.rule_by_id),
            "max_turns": self.max_turns,
        }


def review_project(project: dict, *, meshes: dict[str, dict] | None = None) -> dict:
    return ReviewEngine(project, meshes=meshes).run_all()
