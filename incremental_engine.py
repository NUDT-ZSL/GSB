#!/usr/bin/env python3
"""Affected-scope recomputation with a full replay oracle for verification."""

from __future__ import annotations

import copy
import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from combo_engine import (
    Adjudicator,
    Planner,
    Scenario,
    build_hints,
    compare_truth,
)


def _plan_signature(plan: Any) -> Dict[str, List[Tuple[Any, ...]]]:
    by_student: Dict[str, List[Tuple[Any, ...]]] = {}
    for run in plan.runs:
        by_student.setdefault(run.student_id, []).append(
            (
                run.move_id,
                run.start_frame,
                run.end_frame,
                run.end_kind,
                run.transitioned_to,
            )
        )
    for student in by_student:
        by_student[student].sort()
    return by_student


def plan_changed_runs(base_plan: Any, mutated_plan: Any) -> Set[str]:
    base = _plan_signature(base_plan)
    mutated = _plan_signature(mutated_plan)
    changed_moves: Set[str] = set()
    for student in sorted(set(base) | set(mutated)):
        left = base.get(student, [])
        right = mutated.get(student, [])
        if left == right:
            continue
        for signature in left:
            if signature not in right:
                changed_moves.add(signature[0])
        for signature in right:
            if signature not in left:
                changed_moves.add(signature[0])
    return changed_moves


def _descendant_moves(scenario: Scenario, start_move: str) -> Set[str]:
    visited: Set[str] = set()
    frontier = [start_move]
    while frontier:
        move_id = frontier.pop()
        if move_id in visited:
            continue
        visited.add(move_id)
        frontier.extend(scenario.rules.moves[move_id].transitions)
    for drill in scenario.drills.values():
        for index, move_id in enumerate(drill.move_order):
            if move_id in visited:
                for later in drill.move_order[index + 1 :]:
                    if later not in visited:
                        frontier.append(later)
                        visited.add(later)
    return visited


def affected_move_ids(
    scenario: Scenario, move_id: str, patch: Dict[str, Any]
) -> Set[str]:
    old = scenario.rules.moves[move_id]
    structural = False
    if "buffer_frames" in patch:
        structural = False
    if "hit_window" in patch:
        old_hit = old.hit_window
        new_hit = patch["hit_window"]
        structural = new_hit.get("end", old_hit.end) != old_hit.end
    for field in ("startup_frames", "cancel_window", "recovery_frames", "transitions"):
        if field in patch:
            structural = True
    if structural:
        affected = _descendant_moves(scenario, move_id)
    else:
        affected = {move_id}
    window_changed = (
        (
            "hit_window" in patch
            and (
                patch["hit_window"].get("start", old.hit_window.start)
                != old.hit_window.start
                or patch["hit_window"].get("end", old.hit_window.end)
                != old.hit_window.end
            )
        )
        or "cancel_window" in patch
    )
    if window_changed:
        affected.update(old.transitions)
    mutated = scenario.with_patch(move_id, patch)
    mut_plan = Planner(mutated).plan()
    base_plan = Planner(scenario).plan()
    affected.update(plan_changed_runs(base_plan, mut_plan))
    affected.add(move_id)
    return affected


def affected_frame_ranges(
    scenario: Scenario,
    mutated_plan: Any,
    affected_moves: Set[str],
) -> Dict[str, Tuple[int, int]]:
    ranges: Dict[str, Tuple[int, int]] = {}
    for student_id, drill in scenario.drills.items():
        relevant_runs = [
            run for run in mutated_plan.runs if run.move_id in affected_moves
        ]
        relevant_inputs = [
            event
            for event in scenario.inputs
            if event.student_id == student_id and event.move_key in affected_moves
        ]
        if not relevant_runs and not relevant_inputs:
            continue
        max_buffer = max(
            [scenario.rules.buffer_for(move_id) for move_id in affected_moves]
            + [0]
        )
        starts = [drill.start_frame]
        ends = [drill.start_frame]
        for run in relevant_runs:
            starts.append(run.start_frame)
            ends.append(run.end_frame or run.start_frame)
        for event in relevant_inputs:
            starts.append(event.frame)
            ends.append(event.frame)
        ranges[student_id] = (
            min(starts),
            max(ends) + max_buffer + 2,
        )
    return ranges


def _summary(result: Dict[str, Any]) -> Dict[str, Any]:
    inputs = result["input_results"]
    attributions = result["attributions"]
    causes = ("input_too_early", "late_beyond_buffer", "uncancelable_press")
    truth = compare_truth(
        {
            item["input_index"]: _input_event_stub(result, item)
            for item in inputs
        },
        {item["input_index"]: item for item in inputs},
    )
    return {
        "input_count": len(inputs),
        "hit_count": len(result["hits"]),
        "direct_hit_count": sum(
            1 for hit in result["hits"] if hit["judgment"] == "direct"
        ),
        "buffer_release_count": sum(
            1 for hit in result["hits"] if hit["judgment"] != "direct"
        ),
        "expired_count": sum(1 for item in inputs if item["result"] == "expired"),
        "duplicate_count": sum(1 for item in inputs if item["result"] == "duplicate"),
        "transition_count": len(result["transitions"]),
        "attribution_count": len(attributions),
        "attribution_by_cause": {
            cause: sum(1 for item in attributions if item["category"] == cause)
            for cause in causes
        },
        "truth_match": truth["all_match"],
        "truth_mismatch_count": len(truth["mismatches"]),
        "horizon_frame": max(
            [
                result.get("summary", {}).get("horizon_frame", 0),
                max((hit["hit_frame"] for hit in result["hits"]), default=0),
            ]
        ),
    }


def _input_event_stub(result: Dict[str, Any], item: Dict[str, Any]) -> Any:
    class EventStub:
        pass

    event = EventStub()
    event.input_index = item["input_index"]
    event.student_id = item["student_id"]
    event.move_key = item["move_key"]
    event.frame = item["frame"]
    expected = _find_expected(result["config"], item["input_index"])
    event.expected = expected
    return event


def _find_expected(config: Dict[str, Any], input_index: int) -> Optional[Dict[str, Any]]:
    for event in config.get("inputs", []):
        if event.get("input_index") == input_index:
            return event.get("expected")
    return None


def _sort_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _canonical_for_compare(value: Any) -> Any:
    if isinstance(value, list):
        return [_canonical_for_compare(item) for item in sorted(value, key=_sort_key)]
    if isinstance(value, dict):
        return {key: _canonical_for_compare(item) for key, item in value.items()}
    return value


def compare_results(left: Dict[str, Any], right: Dict[str, Any]) -> Dict[str, Any]:
    keys = [
        "config",
        "run_plan",
        "state_transition_table",
        "state_transition_events",
        "hits",
        "input_results",
        "buffer_log",
        "buffer_events",
        "transitions",
        "attributions",
        "correction_hints",
        "truth_check",
        "summary",
    ]
    mismatches = []
    for key in keys:
        if _canonical_for_compare(left.get(key)) != _canonical_for_compare(right.get(key)):
            mismatches.append(key)
    return {"matches_full": not mismatches, "mismatch_sections": mismatches}


def _replace_scope(
    baseline: Dict[str, Any],
    scoped: Dict[str, Any],
    full_mutated: Dict[str, Any],
    affected_moves: Set[str],
    ranges: Dict[str, Tuple[int, int]],
) -> Dict[str, Any]:
    combined = copy.deepcopy(baseline)
    combined["config"] = full_mutated["config"]
    combined["meta"] = copy.deepcopy(full_mutated["meta"])

    def remove_by_move(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [item for item in items if item.get("move_id") not in affected_moves]

    combined["run_plan"] = remove_by_move(combined["run_plan"]) + scoped["run_plan"]
    combined["state_transition_table"] = (
        remove_by_move(combined["state_transition_table"])
        + scoped["state_transition_table"]
    )
    combined["state_transition_events"] = (
        remove_by_move(combined["state_transition_events"])
        + scoped["state_transition_events"]
    )
    combined["hits"] = remove_by_move(combined["hits"]) + scoped["hits"]
    combined["transitions"] = [
        event
        for event in combined["transitions"]
        if event["from_move_id"] not in affected_moves
        and event["to_move_id"] not in affected_moves
    ] + scoped["transitions"]
    combined["attributions"] = (
        remove_by_move(combined["attributions"]) + scoped["attributions"]
    )

    replaced_inputs = {
        item["input_index"] for item in scoped["input_results"]
    }
    combined["input_results"] = [
        item
        for item in combined["input_results"]
        if item["input_index"] not in replaced_inputs
        and item["move_key"] not in affected_moves
    ] + scoped["input_results"]

    def frame_in_ranges(item: Dict[str, Any]) -> bool:
        student = item["student_id"]
        start, end = ranges.get(student, (item["frame"], item["frame"]))
        return start <= item["frame"] <= end

    combined["buffer_log"] = [
        item
        for item in combined["buffer_log"]
        if item["move_id"] not in affected_moves
        or not frame_in_ranges(item)
    ] + scoped["buffer_log"]
    combined["buffer_events"] = [
        event
        for event in combined["buffer_events"]
        if event["target_move_id"] not in affected_moves
    ] + scoped["buffer_events"]

    combined["run_plan"].sort(
        key=lambda item: (item["student_id"], item["start_frame"], item["move_id"])
    )
    combined["state_transition_table"].sort(
        key=lambda item: (
            item["student_id"],
            item["frame"],
            item["move_id"],
            item["run_id"],
        )
    )
    combined["state_transition_events"].sort(
        key=lambda item: (
            item["student_id"],
            item["frame"],
            item["move_id"],
            item["run_id"],
        )
    )
    combined["hits"].sort(
        key=lambda item: (
            item["student_id"],
            item["hit_frame"],
            item["move_id"],
            item["input_index"],
        )
    )
    combined["input_results"].sort(key=lambda item: item["input_index"])
    combined["buffer_log"].sort(
        key=lambda item: (item["student_id"], item["frame"], item["move_id"])
    )
    combined["buffer_events"].sort(
        key=lambda item: (
            item["frame"],
            item["student_id"],
            item["target_move_id"],
            item["event"],
            item["input_index"],
        )
    )
    combined["transitions"].sort(
        key=lambda item: (item["student_id"], item["frame"], item["input_index"])
    )
    combined["attributions"].sort(
        key=lambda item: (item["press_frame"], item["input_index"], item["attribution_id"])
    )
    combined["correction_hints"] = build_hints(combined["attributions"])

    combined["truth_check"] = compare_truth(
        {
            item["input_index"]: _input_event_stub(combined, item)
            for item in combined["input_results"]
        },
        {item["input_index"]: item for item in combined["input_results"]},
    )
    combined["summary"] = copy.deepcopy(full_mutated["summary"])
    combined["summary"] = _summary(combined)
    return combined


def incremental_recompute(
    baseline_scenario: Scenario,
    move_id: str,
    patch: Dict[str, Any],
    baseline_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if baseline_result is None:
        baseline_result = Adjudicator(baseline_scenario).adjudicate()
    affected = affected_move_ids(baseline_scenario, move_id, patch)
    mutated_scenario = baseline_scenario.with_patch(move_id, patch)
    mutated_plan = Planner(mutated_scenario).plan()
    ranges = affected_frame_ranges(mutated_scenario, mutated_plan, affected)
    scoped = Adjudicator(
        mutated_scenario,
        plan=mutated_plan,
        scope_move_ids=affected,
        scope_frame_ranges=ranges,
    ).adjudicate()
    full_mutated = Adjudicator(mutated_scenario, plan=mutated_plan).adjudicate()
    combined = _replace_scope(
        baseline_result,
        scoped,
        full_mutated,
        affected,
        ranges,
    )
    comparison = compare_results(combined, full_mutated)
    full_frames = len(full_mutated["state_transition_table"])
    recomputed_frames = len(scoped["state_transition_table"])
    report = {
        "move_id": move_id,
        "patch": patch,
        "affected_move_ids": sorted(affected),
        "affected_frame_ranges": {
            student: {"start": value[0], "end": value[1]}
            for student, value in sorted(ranges.items())
        },
        "recomputed_state_rows": recomputed_frames,
        "full_state_rows": full_frames,
        "reused_state_rows": full_frames - recomputed_frames,
        "recomputed_input_count": len(scoped["input_results"]),
        "full_input_count": len(full_mutated["input_results"]),
        "scope_limited": recomputed_frames < full_frames,
        **comparison,
    }
    combined["meta"]["incremental"] = report
    return {
        "incremental": combined,
        "full_mutated": full_mutated,
        "report": report,
    }

