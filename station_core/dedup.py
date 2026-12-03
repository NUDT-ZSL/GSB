"""同实例、同探测逻辑时刻的重复/冲突记录裁决。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .model import Observation
from .timeutil import to_iso_cst


def _sort_candidates(candidates: list[Observation]) -> list[Observation]:
    def key(obs: Observation) -> tuple:
        return (
            obs.fw_tuple,
            obs.code_severity,
            int(obs.is_timeout),
            obs.latency_ms,
            # 末位用负行号：行号越小越应排在前面（即越大越优先 -> 负行号越大）
            -obs.row_no,
            # 终端标识仅作最终稳定键
            tuple(-ord(c) for c in obs.terminal_id),
        )
    return sorted(candidates, key=key, reverse=True)


def resolve_duplicates(observations: list[Observation]) -> tuple[list[Observation], list[dict[str, Any]], list[dict[str, Any]]]:
    """按 ``(instance_id, logical_time)`` 分组裁决。

    返回：
    - kept: 按实例、时刻排序的唯一保留观测；
    - dropped: 被弃记录判定理由清单；
    - groups: 每个同刻组的裁决摘要（含保留/弃用与冲突标记）。
    """
    groups_map: dict[tuple[str, int], list[Observation]] = defaultdict(list)
    for obs in observations:
        groups_map[(obs.instance_id, obs.logical_time)].append(obs)

    kept: list[Observation] = []
    dropped: list[dict[str, Any]] = []
    groups_report: list[dict[str, Any]] = []

    for instance_id, logical_time in sorted(groups_map.keys(), key=lambda k: (k[0], k[1])):
        candidates = groups_map[(instance_id, logical_time)]
        ordered = _sort_candidates(candidates)
        winner = ordered[0]
        kept.append(winner)

        codes = {o.response_code for o in candidates}
        timeouts = {o.is_timeout for o in candidates}
        firmware_versions = {o.firmware for o in candidates}
        is_conflict = len(codes) > 1 or len(timeouts) > 1 or len(firmware_versions) > 1
        is_exact_duplicate = len({(o.response_code, o.is_timeout, round(o.latency_ms, 3),
                                  o.terminal_id, o.firmware) for o in candidates}) == 1

        group_report = {
            "instance_id": instance_id,
            "logical_time": logical_time,
            "logical_iso": to_iso_cst(logical_time),
            "group_size": len(candidates),
            "conflict": bool(is_conflict),
            "exact_duplicate": bool(is_exact_duplicate and len(candidates) > 1),
            "kept_uid": winner.uid,
            "kept_row_no": winner.row_no,
            "kept_terminal_id": winner.terminal_id,
            "kept_firmware": winner.firmware,
            "kept_response_code": winner.response_code,
            "kept_is_timeout": winner.is_timeout,
            "candidate_row_nos": [o.row_no for o in
                                  sorted(candidates, key=lambda o: o.row_no)],
        }
        groups_report.append(group_report)

        for loser in ordered[1:]:
            reason = _build_drop_reason(loser=loser, winner=winner,
                                        group_size=len(candidates),
                                        is_exact_dup=is_exact_duplicate)
            dropped.append({
                "instance_id": instance_id,
                "logical_time": logical_time,
                "logical_iso": to_iso_cst(logical_time),
                "row_no": loser.row_no,
                "batch_id": loser.batch_id,
                "terminal_id": loser.terminal_id,
                "firmware": loser.firmware,
                "response_code": loser.response_code,
                "is_timeout": loser.is_timeout,
                "uid": loser.uid,
                "kept_row_no": winner.row_no,
                "kept_uid": winner.uid,
                "reason": reason,
            })

    kept.sort(key=lambda o: (o.instance_id, o.logical_time, o.row_no))
    return kept, dropped, groups_report


def _build_drop_reason(*, loser: Observation, winner: Observation,
                       group_size: int, is_exact_dup: bool) -> str:
    head = (f"同实例 {loser.instance_id} 同一逻辑时刻 {to_iso_cst(loser.logical_time)} "
            f"存在 {group_size} 条记录；保留行#{winner.row_no}"
            f"（终端 {winner.terminal_id}，固件 {winner.firmware}，"
            f"响应码 {winner.response_code}，超时={winner.is_timeout}）。")

    if is_exact_dup and loser.firmware == winner.firmware and loser.response_code == winner.response_code:
        return head + f"本行（行#{loser.row_no}）为完全重复补传，按原始行序保留最早行，弃用本行。"

    steps: list[str] = []
    if loser.fw_tuple != winner.fw_tuple:
        if loser.fw_tuple < winner.fw_tuple:
            steps.append(
                f"固件版本优先级裁决优先于响应码严重度：本行固件 "
                f"{loser.firmware}({'.'.join(map(str, loser.fw_tuple))}) 低于保留记录 "
                f"{winner.firmware}({'.'.join(map(str, winner.fw_tuple))})，故弃用本行"
                + ("（尽管本行响应码更严重）" if loser.code_severity > winner.code_severity else "")
            )
        else:
            steps.append("固件版本键出现反向异常，按超时/时延/行号确定性键继续裁决")
    elif loser.code_severity < winner.code_severity:
        steps.append(
            f"固件版本相同（{winner.firmware}），按响应码严重度保留更严重观测："
            f"本行码 {loser.response_code}/严重度 {loser.code_severity} 轻于保留码 "
            f"{winner.response_code}/严重度 {winner.code_severity}"
        )
    elif loser.code_severity > winner.code_severity:
        steps.append("同固件下响应码严重度键反向，按超时标记/时延/行号确定性键继续裁决")
    elif winner.is_timeout and not loser.is_timeout:
        steps.append("固件与响应码相同，超时标记冲突，保留带超时标记的观测")
    elif loser.is_timeout and not winner.is_timeout:
        steps.append("固件与响应码相同，超时标记裁决保留带超时标记的观测")
    else:
        steps.append("固件版本、响应码严重度、超时标记与时延均相同，按原始行号/终端标识的确定性顺序弃用本行")
    return head + "判定依据：" + "；".join(steps) + "。"
