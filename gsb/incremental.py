"""Dependency-closure incremental replay and full-recompute comparison."""

from __future__ import annotations

import copy
from collections import deque
from typing import Any

from .adjudication import matches_trigger
from .engine import ReviewEngine
from .generator import canonical_json


MISSING = object()


def first_difference(left: Any, right: Any, path: str = "") -> dict | None:
    if type(left) is not type(right):
        return {
            "field": path or "/",
            "left": left,
            "right": right,
            "reason": "type",
        }
    if isinstance(left, dict):
        keys = sorted(set(left) | set(right))
        for key in keys:
            lv = left.get(key, MISSING)
            rv = right.get(key, MISSING)
            if lv is MISSING or rv is MISSING:
                return {
                    "field": f"{path}/{key}",
                    "left": None if lv is MISSING else lv,
                    "right": None if rv is MISSING else rv,
                    "reason": "missing_key",
                }
            diff = first_difference(lv, rv, f"{path}/{key}")
            if diff is not None:
                return diff
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return {
                "field": path or "/",
                "left": len(left),
                "right": len(right),
                "reason": "length",
            }
        for index, (lv, rv) in enumerate(zip(left, right)):
            diff = first_difference(lv, rv, f"{path}/{index}")
            if diff is not None:
                return diff
        return None
    if left != right:
        return {
            "field": path or "/",
            "left": left,
            "right": right,
            "reason": "value",
        }
    return None


def _rules_map(project: dict) -> dict[str, dict]:
    return {str(rule["id"]): rule for rule in project.get("rules", [])}


def _moves_map(project: dict) -> dict[tuple[int, int], dict]:
    return {
        (int(move["turn"]), int(move.get("index", 0))): move
        for move in project.get("moves", [])
    }


def _changed_rules(project: dict, modified: dict) -> list[str]:
    old = _rules_map(project)
    new = _rules_map(modified)
    return sorted(
        card_id
        for card_id in set(old) | set(new)
        if canonical_json(old.get(card_id)) != canonical_json(new.get(card_id))
    )


def _changed_moves(project: dict, modified: dict) -> list[tuple[int, int]]:
    old = _moves_map(project)
    new = _moves_map(modified)
    return sorted(
        key
        for key in set(old) | set(new)
        if canonical_json(old.get(key)) != canonical_json(new.get(key))
    )


def _dependency_closure(project: dict, modified: dict, changed_rules: list[str]) -> list[str]:
    graph: dict[str, set[str]] = {}
    for source in (project, modified):
        for rule in source.get("rules", []):
            card_id = str(rule["id"])
            graph.setdefault(card_id, set())
            for key in ("conflicts", "suppresses", "depends_on"):
                for target in rule.get(key, []):
                    target = str(target)
                    graph.setdefault(target, set())
                    graph[card_id].add(target)
                    graph[target].add(card_id)
    seen = set(changed_rules)
    queue = deque(changed_rules)
    while queue:
        node = queue.popleft()
        for neighbor in graph.get(node, set()):
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append(neighbor)
    return sorted(seen)


def _move_context(engine: ReviewEngine, turn: int, move: dict, state: dict) -> dict:
    piece_id = move["piece"]
    current_cell = state.get(piece_id, {}).get("cell_id")
    landing = engine._landing_for_move(move)
    actual_cell = engine.board.containing_cell(landing) if landing is not None else None
    return {
        "turn": turn,
        "move_index": int(move.get("index", 0)),
        "piece": piece_id,
        "piece_id": piece_id,
        "from_cell": current_cell,
        "to_cell": actual_cell,
        "requested_to_cell": move.get("to_cell"),
        "landing": list(landing) if landing is not None else None,
        "kind": move.get("kind", "move"),
        "rule": move.get("rule"),
        "rule_ref": move.get("rule"),
        "state": state,
    }


def _trigger_sets_by_turn(
    engine: ReviewEngine,
    project: dict,
    baseline_report: dict,
    interesting_rules: set[str] | None = None,
) -> dict[int, list[set[str]]]:
    rules = _rules_map(project)
    result: dict[int, list[set[str]]] = {}
    for turn_report in baseline_report["turns"]:
        turn = int(turn_report["turn"])
        state = copy.deepcopy(turn_report["state_before"])
        sets: list[set[str]] = []
        for move_report in turn_report["moves"]:
            # The move report and instruction are in the same sorted order.
            instructions = engine.moves_by_turn.get(turn, [])
            if len(sets) >= len(instructions):
                break
            instruction = instructions[len(sets)]
            context = _move_context(engine, turn, instruction, state)
            matched: set[str] = set()
            for card_id, card in rules.items():
                if interesting_rules is not None and card_id not in interesting_rules:
                    continue
                try:
                    if matches_trigger(card.get("trigger", {"all": []}), context):
                        matched.add(card_id)
                except ValueError:
                    matched.add(card_id)
            sets.append(matched)
            if move_report.get("state_changed"):
                state[instruction["piece"]] = {
                    "cell_id": move_report.get("actual_cell"),
                    "point": move_report.get("actual_landing"),
                }
        result[turn] = sets
    return result


def plan_affected_turns(
    project: dict,
    modified: dict,
    baseline_report: dict,
    *,
    baseline_engine: ReviewEngine | None = None,
    modified_engine: ReviewEngine | None = None,
) -> dict:
    changed_rules = _changed_rules(project, modified)
    changed_moves = _changed_moves(project, modified)
    closure = _dependency_closure(project, modified, changed_rules)
    all_turns = [int(t["turn"]) for t in baseline_report["turns"]]
    structural = any(
        canonical_json(project.get(key)) != canonical_json(modified.get(key))
        for key in ("board", "pieces", "initial_state", "max_turns", "placement")
    )
    affected: set[int] = set()
    direct_moves: set[int] = set()
    if structural:
        affected.update(all_turns)

    for turn, _index in changed_moves:
        affected.add(turn)
        direct_moves.add(turn)

    if baseline_engine is None:
        baseline_engine = ReviewEngine(project)
    old_triggers = _trigger_sets_by_turn(
        baseline_engine, project, baseline_report, set(closure) | set(changed_rules)
    )
    if modified_engine is None:
        modified_engine = ReviewEngine(modified, meshes=baseline_engine.meshes)
    new_triggers = _trigger_sets_by_turn(
        modified_engine, modified, baseline_report, set(closure) | set(changed_rules)
    )

    referenced_turns: set[int] = set()
    for turn_report in baseline_report["turns"]:
        turn = int(turn_report["turn"])
        for move_report in turn_report["moves"]:
            if move_report.get("rule_ref") in changed_rules:
                referenced_turns.add(turn)
        old_sets = old_triggers.get(turn, [])
        new_sets = new_triggers.get(turn, [])
        for old_set, new_set in zip(old_sets, new_sets):
            if (old_set or new_set) and (
                bool(old_set & (set(closure) | set(changed_rules)))
                or bool(new_set & (set(closure) | set(changed_rules)))
            ):
                affected.add(turn)
                break
    affected.update(referenced_turns)

    return {
        "changed_rule_cards": changed_rules,
        "changed_moves": [
            {"turn": turn, "index": index} for turn, index in changed_moves
        ],
        "dependency_closure": closure,
        "structural_change": structural,
        "seed_turns": sorted(affected),
        "move_reference_turns": sorted(referenced_turns),
        "direct_move_turns": sorted(direct_moves),
    }


def _replay_incremental(
    engine: ReviewEngine, baseline_report: dict, seed_turns: list[int]
) -> tuple[list[dict], dict]:
    baseline_by_turn = {int(t["turn"]): t for t in baseline_report["turns"]}
    affected = set(seed_turns)
    state_closure: set[int] = set()
    recomputed: list[int] = []
    reused: list[int] = []
    state = engine.initial_state()
    turns: list[dict] = []

    for turn in engine.turn_numbers():
        base = baseline_by_turn.get(turn)
        state_differs = base is None or canonical_json(state) != canonical_json(base["state_before"])
        if turn in affected or state_differs:
            report = engine.run_turn(turn, state)
            recomputed.append(turn)
            if state_differs and turn not in affected:
                state_closure.add(turn)
        else:
            report = copy.deepcopy(base)
            reused.append(turn)
        turns.append(report)
        state = report["state"]

    return turns, {
        "recomputed_turns": recomputed,
        "reused_turns": reused,
        "state_closure_turns": sorted(state_closure),
        "final_affected_turns": sorted(affected | state_closure),
    }


def incremental_review(
    project: dict,
    modified_project: dict,
    *,
    meshes: dict[str, dict] | None = None,
) -> dict:
    baseline_engine = ReviewEngine(project, meshes=meshes)
    baseline_report = baseline_engine.run_all()
    share_meshes = None
    if canonical_json(project.get("pieces")) == canonical_json(modified_project.get("pieces")):
        share_meshes = baseline_engine.meshes
    modified_engine = ReviewEngine(modified_project, meshes=share_meshes)
    full_report = modified_engine.run_all()
    plan = plan_affected_turns(
        project,
        modified_project,
        baseline_report,
        baseline_engine=baseline_engine,
        modified_engine=modified_engine,
    )
    incremental_turns, replay_stats = _replay_incremental(
        modified_engine, baseline_report, plan["seed_turns"]
    )

    full_by_turn = {int(t["turn"]): t for t in full_report["turns"]}
    baseline_by_turn = {int(t["turn"]): t for t in baseline_report["turns"]}
    comparisons = []
    first_divergence = None
    changed_turns = []
    for turn in modified_engine.turn_numbers():
        diff = first_difference(full_by_turn[turn], incremental_turns[turn - 1])
        comparison = {
            "turn": turn,
            "recomputed": turn in set(replay_stats["recomputed_turns"]),
            "consistent": diff is None,
            "first_divergence": diff,
        }
        comparisons.append(comparison)
        if diff is not None and first_divergence is None:
            first_divergence = {"turn": turn, **diff}
        if turn in baseline_by_turn:
            baseline_diff = first_difference(baseline_by_turn[turn], full_by_turn[turn])
        else:
            baseline_diff = {
                "field": "/turn",
                "left": None,
                "right": turn,
                "reason": "turn_added_by_modification",
            }
        if baseline_diff is not None:
            changed_turns.append(
                {
                    "turn": turn,
                    "first_field": baseline_diff["field"],
                    "first_divergence": baseline_diff,
                }
            )

    consistent = first_divergence is None
    if consistent:
        message = "incremental replay and full recomputation agree on every turn"
    else:
        message = (
            f"first divergence at turn {first_divergence['turn']} "
            f"field {first_divergence['field']}"
        )
    incremental_report = {
        "modified": True,
        "affected_turns": plan["seed_turns"],
        "consistent": consistent,
        "first_divergence": first_divergence,
        "plan": plan,
        "replay": replay_stats,
        "comparisons": comparisons,
        "changed_turns": changed_turns,
        "full_comparison": {
            "consistent": consistent,
            "first_divergence": first_divergence,
            "message": message,
        },
    }
    return {
        "baseline_report": baseline_report,
        "modified_report": full_report,
        "incremental_report": incremental_report,
    }
