from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .model import (
    ActionDeclaration,
    LoadIssue,
    Member,
    Scenario,
    TrainingEvent,
    canonical_event_order,
    is_strict_int,
)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(payload: Any, key: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get(key), list):
        return payload[key]
    return []


def _issue(
    issues: list[LoadIssue],
    source: str,
    row: int,
    message: str,
    raw: Any = None,
) -> None:
    issues.append(LoadIssue("E_PARAM", source, row, message, raw))


def load_members(
    path: Path,
    default_threshold: int,
    issues: list[LoadIssue],
) -> dict[str, Member]:
    source = path.name
    try:
        payload = _read_json(path)
    except FileNotFoundError:
        _issue(issues, source, 0, f"文件不存在: {path}")
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        _issue(issues, source, 0, f"无法读取 JSON: {exc}")
        return {}

    rows = _rows(payload, "members")
    if not rows:
        _issue(issues, source, 0, "队员参数表为空或格式不是数组")
        return {}

    candidate_ids: dict[str, list[int]] = {}
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            _issue(issues, source, index, "队员参数行必须是对象", row)
            continue
        member_id = row.get("member_id")
        if isinstance(member_id, str) and member_id:
            candidate_ids.setdefault(member_id, []).append(index)

    members: dict[str, Member] = {}
    required = (
        "member_id",
        "prep_duration",
        "aim_duration",
        "recovery_amount",
        "initial_action_value",
    )
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        missing = [key for key in required if key not in row]
        if missing:
            _issue(
                issues,
                source,
                index,
                f"缺少字段: {', '.join(missing)}",
                row,
            )
            continue

        member_id = row["member_id"]
        if not isinstance(member_id, str) or not member_id:
            _issue(issues, source, index, "member_id 必须是非空字符串", row)
            continue
        if len(candidate_ids.get(member_id, [])) > 1:
            _issue(issues, source, index, f"队员编号重复: {member_id}", row)
            continue

        bad_numbers = [
            key
            for key in required[1:]
            if not is_strict_int(row.get(key))
        ]
        if bad_numbers:
            _issue(
                issues,
                source,
                index,
                f"以下字段必须是整数: {', '.join(bad_numbers)}",
                row,
            )
            continue

        prep = row["prep_duration"]
        aim = row["aim_duration"]
        recovery = row["recovery_amount"]
        initial = row["initial_action_value"]
        if min(prep, aim, recovery, initial) < 0:
            _issue(issues, source, index, "准备/瞄准/恢复/初始行动值不能为负", row)
            continue

        priority = row.get("priority", 1000)
        if not is_strict_int(priority):
            _issue(issues, source, index, "priority 必须是整数", row)
            continue

        threshold = row.get("overflow_threshold", default_threshold)
        if not is_strict_int(threshold) or threshold <= 0:
            _issue(issues, source, index, "overflow_threshold 必须是正整数", row)
            continue

        members[member_id] = Member(
            member_id=member_id,
            prep_duration=prep,
            aim_duration=aim,
            recovery_amount=recovery,
            initial_action_value=initial,
            priority=priority,
            overflow_threshold=threshold,
        )

    for member_id in sorted(candidate_ids):
        if len(candidate_ids[member_id]) > 1 and member_id not in members:
            _issue(
                issues,
                source,
                candidate_ids[member_id][0],
                f"队员编号重复且整组未装载: {member_id}",
                None,
            )

    return members


def load_actions(
    path: Path,
    members: dict[str, Member],
    issues: list[LoadIssue],
) -> list[ActionDeclaration]:
    source = path.name
    try:
        payload = _read_json(path)
    except FileNotFoundError:
        _issue(issues, source, 0, f"文件不存在: {path}")
        return []
    except (OSError, json.JSONDecodeError) as exc:
        _issue(issues, source, 0, f"无法读取 JSON: {exc}")
        return []

    rows = _rows(payload, "actions")
    if not rows:
        _issue(issues, source, 0, "动作声明表为空或格式不是数组")
        return []

    required = (
        "action_id",
        "member_id",
        "declared_at",
        "required_action_value",
        "prerequisite",
        "interruptible",
    )
    candidate_ids: dict[str, list[int]] = {}
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            _issue(issues, source, index, "动作声明行必须是对象", row)
            continue
        action_id = row.get("action_id")
        if isinstance(action_id, str) and action_id:
            candidate_ids.setdefault(action_id, []).append(index)

    actions: list[ActionDeclaration] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        missing = [key for key in required if key not in row]
        if missing:
            _issue(
                issues,
                source,
                index,
                f"缺少字段: {', '.join(missing)}",
                row,
            )
            continue

        action_id = row["action_id"]
        if not isinstance(action_id, str) or not action_id:
            _issue(issues, source, index, "action_id 必须是非空字符串", row)
            continue
        if len(candidate_ids.get(action_id, [])) > 1:
            _issue(issues, source, index, f"动作编号重复: {action_id}", row)
            continue

        member_id = row["member_id"]
        if not isinstance(member_id, str) or member_id not in members:
            _issue(issues, source, index, f"未知队员编号: {member_id!r}", row)
            continue

        if not is_strict_int(row["declared_at"]):
            _issue(issues, source, index, "declared_at 必须是整数", row)
            continue
        if not is_strict_int(row["required_action_value"]):
            _issue(
                issues,
                source,
                index,
                "required_action_value（所需行动值）必须是整数",
                row,
            )
            continue
        if row["declared_at"] < 0 or row["required_action_value"] < 0:
            _issue(issues, source, index, "声明时刻和所需行动值不能为负", row)
            continue

        prerequisite = row["prerequisite"]
        if prerequisite is not None and (
            not isinstance(prerequisite, str) or not prerequisite
        ):
            _issue(issues, source, index, "prerequisite 必须是动作编号或 null", row)
            continue

        interruptible = row["interruptible"]
        if isinstance(interruptible, bool):
            interruptible_bool = interruptible
        elif is_strict_int(interruptible) and interruptible in (0, 1):
            interruptible_bool = bool(interruptible)
        else:
            _issue(issues, source, index, "interruptible 必须是布尔值", row)
            continue

        rush_priority = row.get("rush_priority")
        if rush_priority is not None and not is_strict_int(rush_priority):
            _issue(issues, source, index, "rush_priority 必须是整数或 null", row)
            continue

        actions.append(
            ActionDeclaration(
                action_id=action_id,
                member_id=member_id,
                declared_at=row["declared_at"],
                required_action_value=row["required_action_value"],
                prerequisite=prerequisite,
                interruptible=interruptible_bool,
                rush_priority=rush_priority,
            )
        )

    action_ids = {action.action_id for action in actions}
    valid_actions: list[ActionDeclaration] = []
    for action in actions:
        if action.prerequisite is not None and action.prerequisite not in action_ids:
            original_row = next(
                (
                    index
                    for index, row in enumerate(rows, start=1)
                    if isinstance(row, dict) and row.get("action_id") == action.action_id
                ),
                0,
            )
            _issue(
                issues,
                source,
                original_row,
                f"前置动作不存在: {action.prerequisite}",
                None,
            )
            continue
        if action.prerequisite == action.action_id:
            original_row = next(
                (
                    index
                    for index, row in enumerate(rows, start=1)
                    if isinstance(row, dict) and row.get("action_id") == action.action_id
                ),
                0,
            )
            _issue(issues, source, original_row, "动作不能以自身为前置动作", None)
            continue
        valid_actions.append(action)

    row_by_action_id: dict[str, int] = {}
    for index, row in enumerate(rows, start=1):
        if isinstance(row, dict):
            action_id = row.get("action_id")
            if isinstance(action_id, str) and action_id not in row_by_action_id:
                row_by_action_id[action_id] = index

    cycle_ids: set[str] = set()
    graph = {
        action.action_id: action.prerequisite
        for action in valid_actions
    }
    visiting: list[str] = []
    state: dict[str, int] = {}

    def visit(action_id: str) -> None:
        if state.get(action_id) == 2:
            return
        if state.get(action_id) == 1:
            if action_id in visiting:
                start = visiting.index(action_id)
                cycle_ids.update(visiting[start:])
            return
        state[action_id] = 1
        visiting.append(action_id)
        prerequisite = graph.get(action_id)
        if prerequisite is not None and prerequisite in graph:
            visit(prerequisite)
        visiting.pop()
        state[action_id] = 2

    for action_id in sorted(graph):
        visit(action_id)

    if cycle_ids:
        for action_id in sorted(cycle_ids):
            _issue(
                issues,
                source,
                row_by_action_id.get(action_id, 0),
                f"前置动作形成循环: {action_id}",
                None,
            )
        valid_actions = [
            action for action in valid_actions if action.action_id not in cycle_ids
        ]

    while True:
        remaining_ids = {action.action_id for action in valid_actions}
        broken = [
            action
            for action in valid_actions
            if action.prerequisite is not None
            and action.prerequisite not in remaining_ids
        ]
        if not broken:
            break
        for action in broken:
            _issue(
                issues,
                source,
                row_by_action_id.get(action.action_id, 0),
                f"前置动作不可用: {action.prerequisite}",
                None,
            )
        broken_ids = {action.action_id for action in broken}
        valid_actions = [
            action for action in valid_actions if action.action_id not in broken_ids
        ]

    return sorted(valid_actions, key=lambda item: item.action_id)


def load_events(
    path: Path,
    members: dict[str, Member],
    issues: list[LoadIssue],
) -> list[TrainingEvent]:
    source = path.name
    try:
        payload = _read_json(path)
    except FileNotFoundError:
        _issue(issues, source, 0, f"文件不存在: {path}")
        return []
    except (OSError, json.JSONDecodeError) as exc:
        _issue(issues, source, 0, f"无法读取 JSON: {exc}")
        return []

    rows = _rows(payload, "events")
    if not isinstance(payload, list) and not (
        isinstance(payload, dict) and isinstance(payload.get("events"), list)
    ):
        _issue(issues, source, 0, "事件表格式不是数组")
        return []

    candidate_ids: dict[str, list[int]] = {}
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            _issue(issues, source, index, "事件行必须是对象", row)
            continue
        event_id = row.get("event_id")
        if isinstance(event_id, str) and event_id:
            candidate_ids.setdefault(event_id, []).append(index)

    events: list[TrainingEvent] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        missing = [key for key in ("event_id", "type", "time") if key not in row]
        if missing:
            _issue(issues, source, index, f"缺少字段: {', '.join(missing)}", row)
            continue
        event_id = row["event_id"]
        if not isinstance(event_id, str) or not event_id:
            _issue(issues, source, index, "event_id 必须是非空字符串", row)
            continue
        if len(candidate_ids.get(event_id, [])) > 1:
            _issue(issues, source, index, f"事件编号重复: {event_id}", row)
            continue

        event_type = row["type"]
        if event_type not in ("rush", "coach_stop"):
            _issue(issues, source, index, f"未知事件类型: {event_type!r}", row)
            continue
        if not is_strict_int(row["time"]) or row["time"] < 0:
            _issue(issues, source, index, "事件 time 必须是非负整数", row)
            continue

        member_id = row.get("member_id")
        if event_type == "rush" and not isinstance(member_id, str):
            _issue(issues, source, index, "抢射事件必须指定 member_id", row)
            continue
        if member_id is not None and (
            not isinstance(member_id, str) or member_id not in members
        ):
            _issue(issues, source, index, f"事件指定的队员不存在: {member_id!r}", row)
            continue

        note = row.get("note", "")
        if not isinstance(note, str):
            _issue(issues, source, index, "note 必须是字符串", row)
            continue

        events.append(
            TrainingEvent(
                event_id=event_id,
                event_type=event_type,
                time=row["time"],
                member_id=member_id,
                note=note,
            )
        )

    return sorted(events, key=canonical_event_order)


def load_scenario(
    data_dir: str | Path,
    members_file: str = "members_v1.json",
    version: int = 1,
) -> Scenario:
    data_dir = Path(data_dir)
    issues: list[LoadIssue] = []
    config_path = data_dir / "config.json"
    seed = 0
    default_threshold = 12
    if config_path.exists():
        try:
            config = _read_json(config_path)
            if isinstance(config, dict):
                candidate_seed = config.get("seed", 0)
                if is_strict_int(candidate_seed):
                    seed = candidate_seed
                else:
                    _issue(issues, config_path.name, 0, "config.seed 必须是整数")
                candidate_threshold = config.get(
                    "default_overflow_threshold", default_threshold
                )
                if is_strict_int(candidate_threshold) and candidate_threshold > 0:
                    default_threshold = candidate_threshold
                else:
                    _issue(
                        issues,
                        config_path.name,
                        0,
                        "config.default_overflow_threshold 必须是正整数",
                    )
        except (OSError, json.JSONDecodeError) as exc:
            _issue(issues, config_path.name, 0, f"无法读取 JSON: {exc}")

    members_path = data_dir / members_file
    actions_path = data_dir / "actions.json"
    events_path = data_dir / "events.json"
    members = load_members(members_path, default_threshold, issues)
    actions = load_actions(actions_path, members, issues)
    events = load_events(events_path, members, issues)

    return Scenario(
        seed=seed,
        default_overflow_threshold=default_threshold,
        members=members,
        actions=actions,
        events=events,
        issues=issues,
        source_files={
            "members": str(members_path),
            "actions": str(actions_path),
            "events": str(events_path),
        },
        version=version,
    )


def scenario_fingerprint(scenario: Scenario) -> str:
    payload = scenario.parameter_payload()
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
