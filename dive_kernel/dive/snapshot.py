"""单文件原子快照。

写入流程：先写同目录临时文件并 flush/fsync，再 ``os.replace`` 整体替换。
读取流程：校验状态版本、提交序号与必备字段；任何残缺都拒绝续算，
原快照文件保持不变。
"""

import json
import os
import tempfile

from .errors import DiveError, E_SNAPSHOT_CORRUPT, E_SNAPSHOT_VERSION

STATE_VERSION = "dive-snapshot-1"
REQUIRED_TOP_FIELDS = (
    "state_version",
    "commit_seq",
    "position",
    "calls",
    "terminals",
    "processed_event_keys",
)
REQUIRED_CALL_FIELDS = (
    "call_id",
    "start_time",
    "current_hop",
    "allocation",
    "remaining",
    "trajectory",
    "terminal",
    "terminal_time",
    "terminal_hop",
    "terminal_basis",
    "first_fail_time",
    "retry_attempts",
    "retry_delays",
    "exhausted_before_terminal",
    "ignored_retries",
    "cursor",
    "hop_terminal",
    "rejected",
)


def write_snapshot(path, state):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".snapshot-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def load_snapshot(path):
    """返回校验通过的状态字典；文件不存在时返回 None。"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        raise DiveError(
            E_SNAPSHOT_CORRUPT,
            f"快照文件残缺，拒绝续算：{exc}",
            field=path,
            value=None,
        )
    _validate(state, path)
    return state


def _validate(state, path):
    if not isinstance(state, dict):
        raise DiveError(E_SNAPSHOT_CORRUPT, "快照根节点不是对象", field=path, value=None)
    if state.get("state_version") != STATE_VERSION:
        raise DiveError(
            E_SNAPSHOT_VERSION,
            "快照状态版本不符，拒绝续算",
            field=f"{path}.state_version",
            value=state.get("state_version"),
        )
    for name in REQUIRED_TOP_FIELDS:
        if name not in state:
            raise DiveError(
                E_SNAPSHOT_CORRUPT,
                f"快照缺少必备字段 {name}",
                field=f"{path}.{name}",
                value=None,
            )
    seq = state.get("commit_seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise DiveError(
            E_SNAPSHOT_CORRUPT,
            "快照提交序号非法",
            field=f"{path}.commit_seq",
            value=seq,
        )
    calls = state.get("calls")
    if not isinstance(calls, dict):
        raise DiveError(
            E_SNAPSHOT_CORRUPT, "快照调用状态不是对象", field=f"{path}.calls", value=None
        )
    for call_id, call_state in calls.items():
        if not isinstance(call_state, dict):
            raise DiveError(
                E_SNAPSHOT_CORRUPT,
                "调用状态残缺",
                field=f"{path}.calls.{call_id}",
                value=None,
            )
        for name in REQUIRED_CALL_FIELDS:
            if name not in call_state:
                raise DiveError(
                    E_SNAPSHOT_CORRUPT,
                    f"调用状态缺少字段 {name}",
                    field=f"{path}.calls.{call_id}.{name}",
                    value=None,
                )
    if not isinstance(state.get("terminals"), list):
        raise DiveError(
            E_SNAPSHOT_CORRUPT,
            "已裁决终态集合必须是数组",
            field=f"{path}.terminals",
            value=None,
        )
    if not isinstance(state.get("processed_event_keys"), list):
        raise DiveError(
            E_SNAPSHOT_CORRUPT,
            "已处理事件键集合必须是数组",
            field=f"{path}.processed_event_keys",
            value=None,
        )
