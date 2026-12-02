"""独立参考预测器（验收用）。

本文件**不导入** ``robot_kernel`` 包中的任何实现，只依据任务规格用最朴素
的方式重新实现：输入装载/校验、固定步长推进、空洞等待/补齐策略、全量
重演、闭区间判定、残差与一致性比对。测试与验收脚本用它逐学员逐时刻
核对 ``results/result.json`` 中的预测与重演角度。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# 最小装载
# ---------------------------------------------------------------------------

def load_inputs(input_dir: str | Path) -> dict[str, Any]:
    directory = Path(input_dir)
    with (directory / "level.json").open(encoding="utf-8") as handle:
        level = json.load(handle)
    with (directory / "commands.json").open(encoding="utf-8") as handle:
        commands_doc = json.load(handle)
    with (directory / "network.json").open(encoding="utf-8") as handle:
        network = json.load(handle)
    with (directory / "snapshots.json").open(encoding="utf-8") as handle:
        snapshots_doc = json.load(handle)
    return {
        "level": level,
        "commands": commands_doc["commands"],
        "network": network,
        "snapshots": snapshots_doc["snapshots"],
    }


def joint_ids(level: dict[str, Any]) -> list[str]:
    return [joint["id"] for joint in level["joints"]]


def move_toward_ref(x: float, goal: float, step: float) -> float:
    """独立书写的固定步长推进（规格同内核，但代码独立）。"""
    gap = goal - x
    if abs(gap) <= step:
        return goal
    return x + (step if gap > 0 else -step)


# ---------------------------------------------------------------------------
# 独立指令校验（仅用于交叉核对拒绝条目）
# ---------------------------------------------------------------------------

def reference_validate(
    level: dict[str, Any], raw_commands: list[dict[str, Any]]
) -> dict[str, Any]:
    win_lo = level["time_window"]["start_tick"]
    win_hi = level["time_window"]["end_tick"]
    limits = {j["id"]: (j["min_deg"], j["max_deg"]) for j in level["joints"]}

    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    seen: dict[str, set[int]] = {}
    previous_seq: dict[str, int] = {}

    for index, cmd in enumerate(raw_commands):
        sid = cmd["student_id"]
        seq = cmd["seq"]
        tick = cmd["tick"]
        bad_codes: list[str] = []

        if tick < win_lo or tick > win_hi:
            bad_codes.append("E_TICK")
        for joint_id, value in cmd["targets"].items():
            lo, hi = limits.get(joint_id, (None, None))
            if lo is None or value < lo or value > hi:
                bad_codes.append("E_ANGLE")
                break

        seq_set = seen.setdefault(sid, set())
        if seq in seq_set:
            bad_codes.append("E_DUP")
        elif sid in previous_seq and seq < previous_seq[sid]:
            bad_codes.append("E_ORDER")

        for code in bad_codes:
            rejections.append({"code": code, "student_id": sid, "command_index": index})

        if not bad_codes:
            accepted.append(dict(cmd))

        seq_set.add(seq)
        previous_seq[sid] = seq

    accepted.sort(key=lambda c: (c["tick"], c["seq"]))
    by_student: dict[str, list[dict[str, Any]]] = {}
    for cmd in accepted:
        by_student.setdefault(cmd["student_id"], []).append(cmd)
    return {"accepted_by_student": by_student, "rejections": rejections}


# ---------------------------------------------------------------------------
# 空洞（独立合并实现）
# ---------------------------------------------------------------------------

def reference_holes(network: dict[str, Any], sid: str, level: dict[str, Any]) -> list[dict[str, Any]]:
    lo = level["time_window"]["start_tick"]
    hi = level["time_window"]["end_tick"]
    intervals = []
    for event in network["events"]:
        if event["type"] == "loss_interval" and event["student_id"] == sid:
            start = max(lo, event["start_tick"])
            end = min(hi, event["end_tick"])
            if start <= end:
                intervals.append((start, end))
    intervals.sort()
    merged: list[list[int]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    threshold = level["gap_policy"]["short_hole_max_length"]
    return [
        {"start": start, "end": end, "length": end - start + 1,
         "short": (end - start + 1) <= threshold}
        for start, end in merged
    ]


# ---------------------------------------------------------------------------
# 独立轨迹计算
# ---------------------------------------------------------------------------

def _targets_from(level: dict[str, Any], commands: list[dict[str, Any]], upto_tick: int) -> dict[str, float]:
    targets = {j["id"]: float(j["init_deg"]) for j in level["joints"]}
    ordered = sorted(commands, key=lambda c: (c["tick"], c["seq"]))
    for cmd in ordered:
        if cmd["tick"] > upto_tick:
            break
        for jid, value in cmd["targets"].items():
            targets[jid] = float(value)
    return targets


def reference_replay(level: dict[str, Any], commands: list[dict[str, Any]]) -> dict[int, dict[str, float]]:
    """全量合法指令重演（无空洞策略），返回 tick -> 角度。"""
    ids = joint_ids(level)
    step = float(level["step_deg"])
    hi = level["time_window"]["end_tick"]
    angles = {j["id"]: float(j["init_deg"]) for j in level["joints"]}
    targets = dict(angles)
    result: dict[int, dict[str, float]] = {}
    by_tick: dict[int, list[dict[str, Any]]] = {}
    for cmd in commands:
        by_tick.setdefault(cmd["tick"], []).append(cmd)
    for tick in range(0, hi + 1):
        for cmd in sorted(by_tick.get(tick, []), key=lambda c: c["seq"]):
            for jid, value in cmd["targets"].items():
                targets[jid] = float(value)
        angles = {jid: move_toward_ref(angles[jid], targets[jid], step) for jid in ids}
        result[tick] = dict(angles)
    return result


def reference_predict(
    level: dict[str, Any], commands: list[dict[str, Any]], holes: list[dict[str, Any]]
) -> dict[int, dict[str, float]]:
    """带空洞等待/补齐策略的预测轨迹（独立实现），返回 tick -> 角度。"""
    ids = joint_ids(level)
    step = float(level["step_deg"])
    residual_limit = float(level["residual_limit_deg"])
    hi = level["time_window"]["end_tick"]

    hole_at: dict[int, dict[str, Any]] = {}
    for hole in holes:
        for tick in range(hole["start"], hole["end"] + 1):
            hole_at[tick] = hole

    by_tick: dict[int, list[dict[str, Any]]] = {}
    for cmd in commands:
        by_tick.setdefault(cmd["tick"], []).append(cmd)

    angles = {j["id"]: float(j["init_deg"]) for j in level["joints"]}
    targets = dict(angles)
    result: dict[int, dict[str, float]] = {}
    tick = 0
    while tick <= hi:
        hole = hole_at.get(tick)
        if hole is None:
            for cmd in sorted(by_tick.get(tick, []), key=lambda c: c["seq"]):
                for jid, value in cmd["targets"].items():
                    targets[jid] = float(value)
            angles = {jid: move_toward_ref(angles[jid], targets[jid], step) for jid in ids}
            result[tick] = dict(angles)
            tick += 1
            continue

        start, end = hole["start"], hole["end"]
        entry = dict(angles)
        # 候选补齐：保持末位目标角。
        candidate = dict(entry)
        prev = dict(entry)
        max_edge = 0.0
        candidate_states = []
        for ht in range(start, end + 1):
            candidate = {
                jid: move_toward_ref(candidate[jid], targets[jid], step) for jid in ids
            }
            max_edge = max(
                max_edge, max(abs(candidate[jid] - prev[jid]) for jid in ids)
            )
            candidate_states.append(dict(candidate))
            prev = dict(candidate)

        if hole["short"] or max_edge > residual_limit:
            states = [dict(entry) for _ in range(start, end + 1)]
        else:
            states = candidate_states
        for offset, ht in enumerate(range(start, end + 1)):
            result[ht] = dict(states[offset])
        angles = dict(states[-1])
        tick = end + 1
    return result


def reference_completion(level: dict[str, Any], snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    latest = max(snapshots, key=lambda s: (s["tick"], s["id"]))
    evidence = []
    first_failing = None
    for joint in level["joints"]:
        jid = joint["id"]
        angle = float(latest["angles"][jid])
        lower = joint["target_deg"] - joint["tol_deg"]
        upper = joint["target_deg"] + joint["tol_deg"]
        inside = lower <= angle <= upper
        if angle < lower:
            delta = angle - lower
        elif angle > upper:
            delta = angle - upper
        else:
            delta = 0.0
        evidence.append({"joint_id": jid, "angle": angle, "inside": inside, "boundary_delta": delta})
        if not inside and first_failing is None:
            first_failing = {"joint_id": jid, "angle": angle, "boundary_delta": delta}
    return {
        "completed": first_failing is None,
        "snapshot_id": latest["id"],
        "tick": latest["tick"],
        "first_failing": first_failing,
        "evidence": evidence,
    }


def angles_close(a: dict[str, float], b: dict[str, float], tol: float = 1e-9) -> bool:
    return all(
        math.isclose(float(a[jid]), float(b[jid]), rel_tol=1e-12, abs_tol=tol)
        for jid in a
    )
