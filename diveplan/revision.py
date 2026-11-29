"""Apply local revisions and derive their dependency-closed impact scope."""

from __future__ import annotations

from typing import Any

from .errors import BusinessError, fail
from .util import deep_copy
from .validate import validate_project, validate_revision_entries


TOL = 1e-9


def _find_by_id(items: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
    for item in items:
        if str(item.get("id")) == str(item_id):
            return item
    raise fail("DIVE-E012", f"修订目标不存在: {item_id}", target_id=item_id)


def _resolve_path(root: Any, path: str, *, revision_id: str) -> tuple[Any, Any]:
    parts = path.split(".")
    current = root
    for part in parts[:-1]:
        if isinstance(current, dict):
            if part not in current:
                raise fail(
                    "DIVE-E012",
                    f"修订路径不存在: {path}",
                    revision=revision_id,
                    path=path,
                    missing=part,
                )
            current = current[part]
        elif isinstance(current, list):
            try:
                index = int(part)
            except ValueError as exc:
                raise fail(
                    "DIVE-E012",
                    f"修订路径数组下标非法: {path}",
                    revision=revision_id,
                    path=path,
                    part=part,
                ) from exc
            if index < 0 or index >= len(current):
                raise fail(
                    "DIVE-E012",
                    f"修订路径数组越界: {path}",
                    revision=revision_id,
                    path=path,
                    index=index,
                    length=len(current),
                )
            current = current[index]
        else:
            raise fail(
                "DIVE-E012",
                f"修订路径不是可遍历对象: {path}",
                revision=revision_id,
                path=path,
            )
    leaf = parts[-1]
    if isinstance(current, dict):
        if leaf not in current:
            raise fail(
                "DIVE-E012",
                f"修订字段不存在: {path}",
                revision=revision_id,
                path=path,
                field=leaf,
            )
        return current, leaf
    if isinstance(current, list):
        try:
            index = int(leaf)
        except ValueError as exc:
            raise fail(
                "DIVE-E012",
                f"修订路径数组下标非法: {path}",
                revision=revision_id,
                path=path,
                part=leaf,
            ) from exc
        if index < 0 or index >= len(current):
            raise fail(
                "DIVE-E012",
                f"修订路径数组越界: {path}",
                revision=revision_id,
                path=path,
                index=index,
                length=len(current),
            )
        return current, index
    raise fail(
        "DIVE-E012",
        f"修订路径不是可写对象: {path}",
        revision=revision_id,
        path=path,
    )


def _set_path(root: Any, path: str, value: Any, revision_id: str) -> None:
    parent, leaf = _resolve_path(root, path, revision_id=revision_id)
    if isinstance(parent, dict):
        parent[leaf] = value
    else:
        parent[leaf] = value


def _actions_for_segment(project: dict[str, Any], segment_id: str) -> list[dict[str, Any]]:
    return [
        action
        for action in project["actions"]
        if str(action["segment_id"]) == str(segment_id)
    ]


def _shift_segment_time(
    project: dict[str, Any],
    segment: dict[str, Any],
    delta_s: float,
) -> None:
    segment["start_s"] = float(segment["start_s"]) + delta_s
    segment["end_s"] = float(segment["end_s"]) + delta_s
    for sample in segment["samples"]:
        sample["t_s"] = float(sample["t_s"]) + delta_s
    for action in _actions_for_segment(project, str(segment["id"])):
        action["t_s"] = float(action["t_s"]) + delta_s


def _reanchor_downstream(
    project: dict[str, Any],
    segment_id: str,
    delta_s: float,
) -> None:
    if abs(delta_s) <= TOL:
        return
    segments = project["route"]["segments"]
    found = False
    for segment in segments:
        if found:
            _shift_segment_time(project, segment, delta_s)
        if str(segment["id"]) == str(segment_id):
            found = True


def _apply_route_segment(
    project: dict[str, Any],
    revision: dict[str, Any],
    segment: dict[str, Any],
) -> None:
    path = str(revision["path"])
    value = revision["value"]
    revision_id = str(revision["id"])

    if path == "time_shift_s":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise fail("DIVE-E013", "time_shift_s 必须是数值", revision=revision_id)
        delta = float(value)
        _shift_segment_time(project, segment, delta)
        if bool(revision.get("reanchor_downstream", False)):
            _reanchor_downstream(project, str(segment["id"]), delta)
        return

    if path == "depth_offset_m":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise fail("DIVE-E013", "depth_offset_m 必须是数值", revision=revision_id)
        for sample in segment["samples"]:
            sample["depth_m"] = float(sample["depth_m"]) + float(value)
        return

    if path == "samples":
        if not isinstance(value, list):
            raise fail("DIVE-E013", "samples 修订值必须是数组", revision=revision_id)
        segment["samples"] = deep_copy(value)
        return

    _set_path(segment, path, deep_copy(value), revision_id)


def apply_revision(project: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
    """Return a revised deep copy; the input project is never mutated."""
    revised = deep_copy(project)
    revision_id = str(revision.get("id"))
    revision_type = str(revision.get("type"))
    target_id = str(revision.get("target_id"))
    value = deep_copy(revision.get("value"))

    if revision_type == "route_segment":
        segment = _find_by_id(revised["route"]["segments"], target_id)
        _apply_route_segment(revised, revision, segment)
    elif revision_type == "turbidity_param":
        if target_id == "WATER":
            _set_path(revised["water"], str(revision["path"]), value, revision_id)
        else:
            zone = _find_by_id(revised["turbidity"]["zones"], target_id)
            _set_path(zone, str(revision["path"]), value, revision_id)
    elif revision_type == "turbidity_event":
        event = _find_by_id(revised["events"], target_id)
        _set_path(event, str(revision["path"]), value, revision_id)
    elif revision_type == "water_param":
        _set_path(revised["water"], str(revision["path"]), value, revision_id)
    elif revision_type == "action_threshold":
        action = _find_by_id(revised["actions"], target_id)
        _set_path(action, str(revision["path"]), value, revision_id)
    elif revision_type == "action_reference":
        action = _find_by_id(revised["actions"], target_id)
        path = str(revision["path"])
        if path in {"x_m", "y_m", "depth_m"}:
            _set_path(action["reference"], path, value, revision_id)
        else:
            _set_path(action, path, value, revision_id)
    else:
        raise fail(
            "DIVE-E013",
            f"不支持的修订类型: {revision_type}",
            revision=revision_id,
            type=revision_type,
        )
    return revised


def apply_revisions(
    project: dict[str, Any],
    revisions: list[dict[str, Any]],
    *,
    validate_each: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply revisions sequentially and validate every intermediate state."""
    validate_revision_entries(project, revisions)
    state = deep_copy(project)
    applied: list[dict[str, Any]] = []
    for revision in revisions:
        try:
            new_state = apply_revision(state, revision)
            if validate_each:
                validate_project(new_state, check_revisions=False)
        except BusinessError as exc:
            if exc.code in {"DIVE-E012", "DIVE-E013"}:
                raise
            raise fail(
                "DIVE-E013",
                f"修订 {revision.get('id')} 使工程失去业务合法性: {exc.message}",
                revision=revision.get("id"),
                original_code=exc.code,
                original_name=exc.name,
                original_details=exc.details,
            ) from exc
        state = new_state
        record = deep_copy(revision)
        record["_applied"] = True
        applied.append(record)
    if not validate_each:
        validate_project(state, check_revisions=False)
    return state, applied
