"""Transaction script parsing, savepoint stack planning and script drift.

The parser is a pure structural pass: it walks the ordered steps, simulates
the active savepoint stack and reports the stack tree, per-savepoint parent /
team / covered interval and failure-point annotations.

Any illegal nesting or rollback to a savepoint that does not exist in the
current active stack is rejected with the business code ``E_SAVEPOINT``. The
plan build is atomic: a rejected script yields no plan and the runtime stack
is never touched by the validation itself.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .errors import SavepointError

PLAN_FORMAT = "gate-kernel/savepoint-plan-v1"
DRIFT_FORMAT = "gate-kernel/script-drift-v1"

STRUCTURAL_OPS = {"savepoint", "release", "rollback_to", "commit", "rollback"}


def _as_name(value: Any, step_id: str | None, offset: int) -> str:
    name = str(value or "").strip()
    if not name:
        raise SavepointError(
            "savepoint name must not be empty",
            reason="EMPTY_SAVEPOINT_NAME",
            step_id=step_id,
            offset=offset,
        )
    return name


def build_plan(script: dict[str, Any]) -> dict[str, Any]:
    """Parse a script into a serializable savepoint plan.

    Raises ``SavepointError`` (code E_SAVEPOINT) on structural violations.
    """
    raw_steps = script.get("steps")
    if not isinstance(raw_steps, list):
        raise SavepointError("script.steps must be a list", reason="BAD_SCRIPT")

    steps: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []
    frames: list[dict[str, Any]] = []
    released_names: set[str] = set()
    failure_annotations: list[dict[str, Any]] = []

    for index, raw_step in enumerate(raw_steps, start=1):
        if not isinstance(raw_step, dict):
            raise SavepointError(
                f"step #{index} must be an object", reason="BAD_STEP", offset=index
            )
        step = deepcopy(raw_step)
        step_id = str(step.get("id", f"OFFSET-{index:03d}"))
        step["offset"] = index
        op = str(step.get("op", ""))
        stack_before = [frame["name"] for frame in active]

        if op == "savepoint":
            name = _as_name(step.get("name"), step_id, index)
            if any(frame["name"] == name for frame in active):
                raise SavepointError(
                    f"savepoint {name!r} is already active in the stack",
                    reason="SAVEPOINT_DUPLICATE",
                    step_id=step_id,
                    offset=index,
                    details={
                        "savepoint": name,
                        "active_stack": stack_before,
                        "stack_unchanged": True,
                    },
                )
            explicit_parent = step.get("parent")
            current_top = active[-1]["name"] if active else None
            if explicit_parent is not None and str(explicit_parent).strip() != (
                current_top or ""
            ):
                raise SavepointError(
                    f"savepoint {name!r} declares parent {explicit_parent!r} but the "
                    f"current stack top is {current_top!r}",
                    reason="ILLEGAL_NESTING",
                    step_id=step_id,
                    offset=index,
                    details={
                        "savepoint": name,
                        "declared_parent": explicit_parent,
                        "actual_top": current_top,
                        "active_stack": stack_before,
                        "stack_unchanged": True,
                    },
                )

            kind = step.get("kind")
            team = step.get("team")
            if kind is None:
                kind = "outer" if team in (None, "") else "team"
            kind = str(kind)
            if kind == "outer":
                if active:
                    raise SavepointError(
                        f"outer savepoint {name!r} must be declared at the top level, "
                        f"but stack is {stack_before}",
                        reason="ILLEGAL_NESTING",
                        step_id=step_id,
                        offset=index,
                        details={"active_stack": stack_before, "stack_unchanged": True},
                    )
                team = None
            elif kind == "team":
                if not any(frame["kind"] == "outer" for frame in active):
                    raise SavepointError(
                        f"team savepoint {name!r} (team={team!r}) has no outer "
                        "savepoint ancestor",
                        reason="TEAM_SAVEPOINT_WITHOUT_OUTER",
                        step_id=step_id,
                        offset=index,
                        details={"active_stack": stack_before, "stack_unchanged": True},
                    )
            elif kind not in ("checkpoint", "inner"):
                raise SavepointError(
                    f"unknown savepoint kind {kind!r} for {name!r}",
                    reason="BAD_SAVEPOINT_KIND",
                    step_id=step_id,
                    offset=index,
                )

            instance = f"sp-{len(frames) + 1:03d}"
            parent_instance = active[-1]["instance"] if active else None
            frame = {
                "instance": instance,
                "name": name,
                "kind": kind,
                "team": team if team not in (None, "") else None,
                "parent": current_top,
                "parent_instance": parent_instance,
                "children": [],
                "start_offset": index,
                "start_step_id": step_id,
                "end_offset": None,
                "end_step_id": None,
                "status": "ACTIVE",
                "note": step.get("note"),
            }
            if active:
                active[-1]["children"].append(instance)
            frames.append(frame)
            active.append(frame)

        elif op == "release":
            name = _as_name(step.get("name"), step_id, index)
            match_index = next(
                (i for i, frame in enumerate(active) if frame["name"] == name), None
            )
            if match_index is None:
                reason = (
                    "SAVEPOINT_ALREADY_RELEASED"
                    if name in released_names
                    else "SAVEPOINT_NOT_FOUND"
                )
                raise SavepointError(
                    f"cannot release savepoint {name!r}: it is not in the active stack",
                    reason=reason,
                    step_id=step_id,
                    offset=index,
                    details={
                        "savepoint": name,
                        "active_stack": stack_before,
                        "released_names": sorted(released_names),
                        "stack_unchanged": True,
                    },
                )
            popped = active[match_index:]
            for frame in popped:
                frame["status"] = "RELEASED"
                frame["end_offset"] = index
                frame["end_step_id"] = step_id
                released_names.add(frame["name"])
            active = active[:match_index]

        elif op == "rollback_to":
            name = _as_name(step.get("name"), step_id, index)
            if not any(frame["name"] == name for frame in active):
                reason = (
                    "ROLLBACK_TARGET_ALREADY_RELEASED"
                    if name in released_names
                    else "ROLLBACK_TARGET_NOT_FOUND"
                )
                raise SavepointError(
                    f"rollback statement targets savepoint {name!r} which does not "
                    "exist in the current active stack",
                    reason=reason,
                    step_id=step_id,
                    offset=index,
                    details={
                        "target_savepoint": name,
                        "active_stack": stack_before,
                        "released_names": sorted(released_names),
                        "stack_unchanged": True,
                    },
                )
            # A rollback-to statement does not pop the target in the plan model.

        elif op in ("commit", "rollback", "insert", "update", "delete", "cert_check",
                    "acquire_lock", "release_lock", "sql"):
            pass
        else:
            raise SavepointError(
                f"unknown operation {op!r} at step {step_id}",
                reason="UNKNOWN_OPERATION",
                step_id=step_id,
                offset=index,
            )

        stack_after = [frame["name"] for frame in active]
        top_frame = active[-1] if active else None
        step["ownership"] = {
            "stack_before": stack_before,
            "stack_after": stack_after,
            "top_before": stack_before[-1] if stack_before else None,
            "top_after": stack_after[-1] if stack_after else None,
            "owner_team_after": top_frame["team"] if top_frame else None,
            "owner_instance_after": top_frame["instance"] if top_frame else None,
        }
        marker = step.get("failure_point")
        if marker:
            failure_annotations.append(
                {
                    "step_id": step_id,
                    "offset": index,
                    "marker": marker,
                    "op": op,
                    "ownership": step["ownership"],
                }
            )
        steps.append(step)

    last_offset = len(raw_steps)
    for frame in frames:
        if frame["status"] == "ACTIVE":
            frame["status"] = "OPEN_AT_END"
            frame["end_offset"] = last_offset
            frame["end_step_id"] = str(raw_steps[-1].get("id", f"OFFSET-{last_offset:03d}"))

    savepoints = []
    for frame in frames:
        covered = [
            step["id"]
            for step in steps
            if frame["start_offset"] <= step["offset"] <= (frame["end_offset"] or last_offset)
        ]
        savepoints.append(
            {
                "instance": frame["instance"],
                "name": frame["name"],
                "kind": frame["kind"],
                "team": frame["team"],
                "parent": frame["parent"],
                "parent_instance": frame["parent_instance"],
                "children": list(frame["children"]),
                "start_offset": frame["start_offset"],
                "start_step_id": frame["start_step_id"],
                "end_offset": frame["end_offset"],
                "end_step_id": frame["end_step_id"],
                "status": frame["status"],
                "interval": {
                    "from_offset": frame["start_offset"],
                    "to_offset": frame["end_offset"],
                },
                "covered_step_ids": covered,
                "covered_offsets": list(
                    range(frame["start_offset"], (frame["end_offset"] or last_offset) + 1)
                ),
                "note": frame.get("note"),
            }
        )

    by_instance = {item["instance"]: item for item in savepoints}

    def build_tree(instance: str) -> dict[str, Any]:
        node = deepcopy(by_instance[instance])
        node["child_savepoints"] = [
            build_tree(child) for child in by_instance[instance]["children"]
        ]
        return node

    roots = [item["instance"] for item in savepoints if item["parent_instance"] is None]
    tree = [build_tree(instance) for instance in roots]

    step_index = {step["id"]: step for step in steps}
    return {
        "format": PLAN_FORMAT,
        "script_id": script.get("script_id"),
        "script_name": script.get("script_name"),
        "script_version": script.get("script_version"),
        "total_statements": len(steps),
        "validation": "OK",
        "savepoint_count": len(savepoints),
        "tree": tree,
        "savepoints": savepoints,
        "steps": steps,
        "step_index": step_index,
        "failure_annotations": failure_annotations,
    }


def descendant_names(plan: dict[str, Any], target_name: str) -> set[str]:
    """Return target name plus all savepoint names nested under it in the plan."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for item in plan["savepoints"]:
        by_name.setdefault(item["name"], []).append(item)
    targets = by_name.get(target_name, [])
    if not targets:
        return {target_name}
    # Active names are unique at any point; the declaration record is enough
    # for ownership subtree accounting in these scripts.
    target = targets[0]
    result = {target["name"]}
    stack = [target["instance"]]
    by_instance = {item["instance"]: item for item in plan["savepoints"]}
    while stack:
        instance = stack.pop()
        for child_instance in by_instance[instance]["children"]:
            child = by_instance[child_instance]
            result.add(child["name"])
            stack.append(child_instance)
    return result


def _ownership_signature(step: dict[str, Any]) -> tuple[Any, ...]:
    ownership = step.get("ownership", {})
    return (
        ownership.get("top_after"),
        ownership.get("owner_team_after"),
        tuple(ownership.get("stack_after", [])),
    )


def compare_scripts(base_script: dict[str, Any], modified_script: dict[str, Any]) -> dict[str, Any]:
    """Compare two scripts and mark statement intervals whose savepoint ownership changed."""
    base_plan = build_plan(base_script)
    mod_plan = build_plan(modified_script)
    base_steps = {step["id"]: step for step in base_plan["steps"]}
    mod_steps = {step["id"]: step for step in mod_plan["steps"]}

    changed_steps: list[dict[str, Any]] = []
    common_ids = [sid for sid in base_steps if sid in mod_steps]
    for step_id in common_ids:
        base_step = base_steps[step_id]
        mod_step = mod_steps[step_id]
        changes: list[dict[str, Any]] = []
        if _ownership_signature(base_step) != _ownership_signature(mod_step):
            changes.append(
                {
                    "field": "savepoint_ownership",
                    "base": {
                        "top": base_step["ownership"].get("top_after"),
                        "team": base_step["ownership"].get("owner_team_after"),
                        "stack": base_step["ownership"].get("stack_after"),
                    },
                    "modified": {
                        "top": mod_step["ownership"].get("top_after"),
                        "team": mod_step["ownership"].get("owner_team_after"),
                        "stack": mod_step["ownership"].get("stack_after"),
                    },
                }
            )
        if base_step.get("team") != mod_step.get("team"):
            changes.append(
                {
                    "field": "step.team",
                    "base": base_step.get("team"),
                    "modified": mod_step.get("team"),
                }
            )
        base_values = base_step.get("values") if isinstance(base_step.get("values"), dict) else {}
        mod_values = mod_step.get("values") if isinstance(mod_step.get("values"), dict) else {}
        if base_values.get("team_id") != mod_values.get("team_id"):
            changes.append(
                {
                    "field": "values.team_id",
                    "base": base_values.get("team_id"),
                    "modified": mod_values.get("team_id"),
                }
            )
        if changes:
            changed_steps.append(
                {
                    "step_id": step_id,
                    "base_offset": base_step["offset"],
                    "modified_offset": mod_step["offset"],
                    "op": base_step.get("op"),
                    "changes": changes,
                }
            )

    added_ids = [sid for sid in mod_steps if sid not in base_steps]
    removed_ids = [sid for sid in base_steps if sid not in mod_steps]

    savepoint_changes: list[dict[str, Any]] = []
    base_sp = {item["start_step_id"]: item for item in base_plan["savepoints"]}
    mod_sp = {item["start_step_id"]: item for item in mod_plan["savepoints"]}
    for start_id in sorted(set(base_sp) & set(mod_sp)):
        left = base_sp[start_id]
        right = mod_sp[start_id]
        diffs = {}
        for field in ("name", "kind", "team", "parent", "start_offset", "end_offset", "status"):
            if left.get(field) != right.get(field):
                diffs[field] = {"base": left.get(field), "modified": right.get(field)}
        if diffs:
            savepoint_changes.append({"start_step_id": start_id, "diffs": diffs})

    # Merge consecutive changed base offsets into intervals.
    changed_sorted = sorted(changed_steps, key=lambda item: item["base_offset"])
    intervals: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    for item in changed_sorted:
        if current and item["base_offset"] == current[-1]["base_offset"] + 1:
            current.append(item)
        else:
            if current:
                intervals.append(_interval_record(len(intervals) + 1, current))
            current = [item]
    if current:
        intervals.append(_interval_record(len(intervals) + 1, current))

    markers = [
        {
            "marker_id": interval["interval_id"],
            "code": "SAVEPOINT_OWNERSHIP_CHANGED",
            "base_offsets": interval["base_offsets"],
            "base_interval": interval["base_interval"],
            "modified_interval": interval["modified_interval"],
            "step_ids": interval["step_ids"],
            "summary": interval["change_summary"],
            "action_hint": "调度员需判断换班班组配置是否要按新归属重放",
        }
        for interval in intervals
    ]

    return {
        "format": DRIFT_FORMAT,
        "base_script_id": base_script.get("script_id"),
        "modified_script_id": modified_script.get("script_id"),
        "identical": not changed_steps and not added_ids and not removed_ids and not savepoint_changes,
        "changed_step_count": len(changed_steps),
        "added_step_ids": added_ids,
        "removed_step_ids": removed_ids,
        "savepoint_changes": savepoint_changes,
        "affected_intervals": intervals,
        "trace_markers": markers,
    }


def _interval_record(interval_number: int, members: list[dict[str, Any]]) -> dict[str, Any]:
    base_offsets = [member["base_offset"] for member in members]
    mod_offsets = [member["modified_offset"] for member in members]
    field_summary: dict[str, set[str]] = {}
    for member in members:
        for change in member["changes"]:
            field_summary.setdefault(change["field"], set()).add(
                f"{change.get('base')} -> {change.get('modified')}"
            )
    change_summary = {
        field: sorted(values) for field, values in sorted(field_summary.items())
    }
    return {
        "interval_id": f"DRIFT-I{interval_number:02d}",
        "base_interval": {"from_offset": min(base_offsets), "to_offset": max(base_offsets)},
        "modified_interval": {"from_offset": min(mod_offsets), "to_offset": max(mod_offsets)},
        "base_offsets": base_offsets,
        "modified_offsets": mod_offsets,
        "step_ids": [member["step_id"] for member in members],
        "members": members,
        "change_summary": change_summary,
    }
