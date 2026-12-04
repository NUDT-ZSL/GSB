"""读取动作清单与台账，建立每个交接动作的事务边界。"""

from __future__ import annotations

import json

from .models import BuiltAction, Declaration, Injection


def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_ledger(path: str) -> tuple[dict[str, str], dict[str, str]]:
    """返回 (容器当前状态, 样本当前归属容器)。"""
    doc = _load_json(path)
    container_state = {
        row["container_id"]: row["state"] for row in doc["containers"]
    }
    sample_loc = {row["barcode"]: row["container_id"] for row in doc["samples"]}
    return container_state, sample_loc


def load_injections(path: str) -> dict[tuple[str, str], Injection]:
    doc = _load_json(path)
    result: dict[tuple[str, str], Injection] = {}
    for row in doc.get("injections", []):
        injection = Injection(
            action_id=row["action_id"],
            stage=row["stage"],
            failure_type=row["failure_type"],
        )
        result[(injection.action_id, injection.stage)] = injection
    return result


def build_actions(actions_path: str,
                  known_containers: set[str]) -> list[BuiltAction]:
    """按动作编号归并声明，建立事务边界与参与容器集合。

    - 同一动作内对同一容器重复声明：按声明顺序保留最后一次意图，
      被覆盖的声明保留并标记 dropped，账目可逐条核对。
    - 任一声明引用台账中不存在的容器：整动作标记 INVALID 并保留原因。
    """
    doc = _load_json(actions_path)
    built: list[BuiltAction] = []
    for raw_action in doc["actions"]:
        action_id = raw_action["action_id"]
        declarations = [
            Declaration(
                seq=row["seq"],
                container_id=row["container_id"],
                target_state=row["target_state"],
                barcode=row.get("barcode"),
                from_container=row.get("from_container"),
                to_container=row.get("to_container"),
                event_type=row.get("event_type", "CONTAINER_STATE_CHANGE"),
            )
            for row in raw_action["declarations"]
        ]

        latest_index: dict[str, int] = {}
        for index, decl in enumerate(declarations):
            latest_index[decl.container_id] = index
        for index, decl in enumerate(declarations):
            if latest_index[decl.container_id] != index:
                decl.dropped = True
                decl.drop_reason = (
                    f"同一动作内容器 {decl.container_id} 出现重复声明，"
                    f"声明序号 {decl.seq} 被后续声明覆盖，保留最后一次意图")

        unknown = sorted({
            decl.container_id for decl in declarations
            if decl.container_id not in known_containers
        })
        participant = sorted({
            decl.container_id for decl in declarations if not decl.dropped
        })
        action = BuiltAction(
            action_id=action_id,
            declarations=declarations,
            participant_containers=participant,
        )
        if unknown:
            action.valid = False
            action.invalid_reason = (
                f"引用的容器不在容器位置台账中: {', '.join(unknown)}")
        built.append(action)
    return built

