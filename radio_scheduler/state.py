"""调度状态、检查点位置与恢复偏移的持久化（带版本标记）。"""

import os

from .constants import STATE_VERSION
from .io_utils import read_json, write_json


class StateVersionError(RuntimeError):
    pass


def initial_state(workdir, input_fingerprint, plan, mode):
    return {
        "state_version": STATE_VERSION,
        "input_fingerprint": input_fingerprint,
        "mode": mode,
        "workdir": workdir,
        "clock": 0,
        "next_batch_index": 0,
        "shards": {},
        "checkpoints": [],
        "events": plan["events"],
        "consumed_events": [],
        "batches": [],
        "recoveries": [],
        "retention_log": [],
        "accounting": [],
        "warnings": [],
        "plan_snapshot": plan["batches"],
        "completed_slot_hours": 0,
        "recompute_slot_hours": 0,
    }


def save_state(path, state):
    write_json(path, state)


def load_state(path, expected_fingerprint):
    """载入状态并校验版本与输入指纹；版本不符直接拒绝继续编排。"""
    if not os.path.exists(path):
        return None
    state = read_json(path)
    if state.get("state_version") != STATE_VERSION:
        raise StateVersionError(
            f"状态文件版本 {state.get('state_version')} 与程序版本 {STATE_VERSION} 不符，拒绝继续编排"
        )
    if state.get("input_fingerprint") != expected_fingerprint:
        raise StateVersionError("输入文件相对状态快照已变化，拒绝继续编排")
    return state
