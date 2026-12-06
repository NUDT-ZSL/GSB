# 持久化：每次审阅的步骤事件、冲突记录与批注解析稿按
# 解答标识与轮次写入本地文件，可检索、可对照上一轮。
from __future__ import annotations

import json
import os
from typing import Any


def _solution_dir(store_dir: str, solution_id: str) -> str:
    return os.path.join(store_dir, solution_id)


def list_rounds(store_dir: str, solution_id: str) -> list[int]:
    directory = _solution_dir(store_dir, solution_id)
    if not os.path.isdir(directory):
        return []
    rounds = []
    for name in os.listdir(directory):
        if name.startswith("round_") and name.endswith(".json"):
            rounds.append(int(name[len("round_"):-len(".json")]))
    return sorted(rounds)


def save_record(store_dir: str, solution_id: str, result: dict[str, Any]) -> int:
    rounds = list_rounds(store_dir, solution_id)
    next_round = (rounds[-1] + 1) if rounds else 1
    directory = _solution_dir(store_dir, solution_id)
    os.makedirs(directory, exist_ok=True)
    payload = {"solution_id": solution_id, "round": next_round, **result}
    path = os.path.join(directory, f"round_{next_round:03d}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return next_round


def load_record(store_dir: str, solution_id: str, round_no: int) -> dict[str, Any]:
    path = os.path.join(_solution_dir(store_dir, solution_id), f"round_{round_no:03d}.json")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _conflict_key(conflict: dict[str, Any]) -> tuple:
    return (
        conflict.get("step_index"),
        conflict.get("category"),
        conflict.get("rule_id", ""),
        conflict.get("detail", ""),
    )


def diff_rounds(store_dir: str, solution_id: str) -> dict[str, Any]:
    rounds = list_rounds(store_dir, solution_id)
    if len(rounds) < 2:
        return {"solution_id": solution_id, "error": "轮次不足，至少需要两轮记录"}
    prev = load_record(store_dir, solution_id, rounds[-2])
    curr = load_record(store_dir, solution_id, rounds[-1])
    prev_keys = {_conflict_key(c) for c in prev.get("conflicts", [])}
    curr_keys = {_conflict_key(c) for c in curr.get("conflicts", [])}
    resolved = sorted(prev_keys - curr_keys)
    persisting = sorted(prev_keys & curr_keys)
    added = sorted(curr_keys - prev_keys)
    return {
        "solution_id": solution_id,
        "prev_round": rounds[-2],
        "curr_round": rounds[-1],
        "resolved": [list(k) for k in resolved],
        "persisting": [list(k) for k in persisting],
        "added": [list(k) for k in added],
    }
