"""Prefix-reuse incremental replay with an independent full-run comparison."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .engine import EngineResult, SessionData, run_engine
from .errors import GuideError, input_error


@dataclass
class IncrementalOutcome:
    baseline: EngineResult
    full: EngineResult
    incremental: EngineResult
    modified_interactions: list[dict[str, Any]]
    mutations_applied: list[dict[str, Any]]
    affected_start: int
    report: dict[str, Any]

    @property
    def matched(self) -> bool:
        return bool(self.report["match"])


def _merge_patch(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(target)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_patch(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def apply_mutations(
    interactions: list[dict[str, Any]], mutation_spec: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    if not isinstance(mutation_spec, dict):
        raise input_error("mutation specification must be an object")
    mutations = mutation_spec.get("mutations")
    if not isinstance(mutations, list) or not mutations:
        raise input_error("mutation specification requires a non-empty mutations array")

    current = copy.deepcopy(interactions)
    applied: list[dict[str, Any]] = []
    affected_start: int | None = None
    for order, raw_mutation in enumerate(mutations):
        if not isinstance(raw_mutation, dict):
            raise input_error(f"mutation[{order}] must be an object")
        operation = raw_mutation.get("op")
        index = raw_mutation.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise input_error(f"mutation[{order}].index must be an integer")
        if operation == "insert":
            if index < 0 or index > len(current):
                raise input_error(
                    f"insert index {index} outside [0, {len(current)}]",
                    details={"mutation_order": order},
                )
            interaction = raw_mutation.get("interaction")
            if not isinstance(interaction, dict):
                raise input_error(f"mutation[{order}].interaction must be an object")
            current.insert(index, copy.deepcopy(interaction))
            affected_start = index if affected_start is None else min(affected_start, index)
        elif operation == "delete":
            if index < 0 or index >= len(current):
                raise input_error(
                    f"delete index {index} outside [0, {len(current) - 1}]",
                    details={"mutation_order": order},
                )
            current.pop(index)
            affected_start = index if affected_start is None else min(affected_start, index)
        elif operation == "modify":
            if index < 0 or index >= len(current):
                raise input_error(
                    f"modify index {index} outside [0, {len(current) - 1}]",
                    details={"mutation_order": order},
                )
            patch = raw_mutation.get("interaction")
            if not isinstance(patch, dict):
                raise input_error(f"mutation[{order}].interaction must be an object")
            if not isinstance(current[index], dict):
                raise input_error(f"interaction {index} is not an object")
            current[index] = _merge_patch(current[index], patch)
            affected_start = index if affected_start is None else min(affected_start, index)
        else:
            raise input_error(f"unknown mutation op: {operation}", details={"mutation_order": order})
        applied.append({"order": order, **copy.deepcopy(raw_mutation)})

    if not current:
        raise input_error("mutations produced an empty interaction sequence")
    for index, item in enumerate(current):
        if isinstance(item, dict):
            item["step"] = index
    assert affected_start is not None
    return current, applied, affected_start


def _step_digest(step: dict[str, Any]) -> str:
    payload = json.dumps(step, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _top_level_diff(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    keys = sorted(set(left) | set(right))
    return [
        key
        for key in keys
        if json.dumps(left.get(key), ensure_ascii=False, sort_keys=True)
        != json.dumps(right.get(key), ensure_ascii=False, sort_keys=True)
    ]


def compare_full_and_incremental(
    full: EngineResult, incremental: EngineResult
) -> dict[str, Any]:
    step_comparisons: list[dict[str, Any]] = []
    first_mismatch: int | None = None
    mismatch_detail: dict[str, Any] | None = None
    total = max(len(full.steps), len(incremental.steps))
    for index in range(total):
        left = full.steps[index] if index < len(full.steps) else None
        right = incremental.steps[index] if index < len(incremental.steps) else None
        matched = left == right
        comparison: dict[str, Any] = {
            "step": index,
            "match": matched,
            "full_sha256": None if left is None else _step_digest(left),
            "incremental_sha256": None if right is None else _step_digest(right),
        }
        if not matched and first_mismatch is None:
            first_mismatch = index
            diff_fields = (
                ["missing_step"]
                if left is None or right is None
                else _top_level_diff(left, right)
            )
            comparison["different_fields"] = diff_fields
            mismatch_detail = {
                "step": index,
                "different_fields": diff_fields,
                "full_present": left is not None,
                "incremental_present": right is not None,
                "full_values": (
                    None
                    if left is None
                    else {field: left.get(field) for field in diff_fields}
                ),
                "incremental_values": (
                    None
                    if right is None
                    else {field: right.get(field) for field in diff_fields}
                ),
            }
        step_comparisons.append(comparison)
    return {
        "match": first_mismatch is None and len(full.steps) == len(incremental.steps),
        "first_mismatch_step": first_mismatch,
        "full_step_count": len(full.steps),
        "incremental_step_count": len(incremental.steps),
        "step_comparisons": step_comparisons,
        "mismatch_detail": mismatch_detail,
    }


def run_incremental(
    session: SessionData, mutation_spec: dict[str, Any]
) -> IncrementalOutcome:
    baseline = run_engine(session)
    modified, applied, affected_start = apply_mutations(
        session.interactions, mutation_spec
    )
    if affected_start > len(baseline.steps):
        raise input_error(
            f"affected start {affected_start} exceeds baseline step count {len(baseline.steps)}"
        )
    initial_state = (
        baseline.state_snapshots[affected_start - 1]
        if affected_start > 0
        else None
    )
    try:
        incremental = run_engine(
            session,
            modified,
            start_index=affected_start,
            initial_state=initial_state,
        )
    except GuideError as exc:
        partial = exc.partial or {}
        suffix_steps = partial.get("steps", [])
        if affected_start > 0:
            partial["steps"] = (
                copy.deepcopy(baseline.steps[:affected_start]) + suffix_steps
            )
            partial["processed_steps"] = len(partial["steps"])
        exc.partial = partial
        raise
    if affected_start > 0:
        incremental.steps = (
            copy.deepcopy(baseline.steps[:affected_start]) + incremental.steps
        )
        incremental.state_snapshots = (
            copy.deepcopy(baseline.state_snapshots[:affected_start])
            + incremental.state_snapshots
        )
        incremental.visibility_history = (
            copy.deepcopy(baseline.visibility_history[:affected_start])
            + incremental.visibility_history
        )
    full = run_engine(session, modified)
    comparison = compare_full_and_incremental(full, incremental)
    report = {
        "schema_version": 1,
        "implementation": "prefix-snapshot + affected-suffix replay",
        "mutations_applied": applied,
        "affected_start": affected_start,
        "dependency_interval": {
            "start": affected_start,
            "end_exclusive": len(modified),
            "prefix_steps_reused": affected_start,
            "suffix_steps_recomputed": len(modified) - affected_start,
            "reason": (
                "attention, alert, prompt and memory state form a forward recurrence; "
                "the earliest mutated step is therefore the conservative dependency boundary"
            ),
        },
        "baseline_step_count": len(baseline.steps),
        "modified_step_count": len(modified),
        **comparison,
    }
    return IncrementalOutcome(
        baseline=baseline,
        full=full,
        incremental=incremental,
        modified_interactions=modified,
        mutations_applied=applied,
        affected_start=affected_start,
        report=report,
    )
