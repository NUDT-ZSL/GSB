"""补传与改接候选动作排序与建议序列。"""

from __future__ import annotations

from .backup import REJECTED_BUFFER, REJECTED_RATE
from .model import LossReason, RetransmitCode


def build_action_plan(scenario, policy, gap_report, takeover_report, retransmit_report):
    actions = []
    seen = set()
    retransmit_by_interval = {}
    for row in retransmit_report.get("feasible", []) + retransmit_report.get("infeasible", []):
        retransmit_by_interval[(row["instrument_id"], row["start_slot"], row["end_slot"])] = row

    for interval in gap_report["intervals"]:
        iid = interval["instrument_id"]
        inst = scenario.instruments[iid]
        key = (iid, interval["start_slot"], interval["end_slot"])
        settlement = retransmit_by_interval.get(key)
        if interval["primary_reason"] == LossReason.SWITCH_GAP:
            action_key = (iid, "RETRANSMIT")
            if action_key in seen:
                continue
            seen.add(action_key)
            if settlement and settlement["code"] == RetransmitCode.OK:
                action_type = "RETRANSMIT"
                target = settlement["target_gateway_id"]
                trigger = (f"恢复时刻 {settlement['recovery_slot']} 后在补传窗 "
                           f"{policy.retransmit_window} 内补传")
                feasible = True
            else:
                action_type = "RETRANSMIT"
                target = inst.gateway_id
                trigger = "恢复后触发补传（待结算）"
                feasible = False
        else:
            action_key = (iid, "REDIRECT")
            if action_key in seen:
                continue
            seen.add(action_key)
            action_type = "REDIRECT"
            target = interval["target_gateway_id"]
            trigger = f"节点 {interval['gateway_id']} 缺口超限，改接备用网关"
            feasible = interval["primary_reason"] != LossReason.BACKUP_OVERFLOW
        actions.append({
            "instrument_id": iid,
            "importance": inst.importance,
            "gap_duration": interval["duration_slots"],
            "missing_messages": interval["missing_messages"],
            "action_type": action_type,
            "target_gateway_id": target,
            "trigger_condition": trigger,
            "expected_gap_closure": interval["missing_messages"],
            "feasible": feasible,
            "reason_code": settlement["code"] if settlement else None,
        })

    # 改接侧：无法在承接上界内承接的仪器也给出 REDIRECT 动作（标记不可行）。
    for row in takeover_report["instruments"]:
        if row["status"] in (REJECTED_RATE, REJECTED_BUFFER) and \
                (row["instrument_id"], "REDIRECT") not in seen:
            inst = scenario.instruments[row["instrument_id"]]
            actions.append({
                "instrument_id": inst.instrument_id,
                "importance": inst.importance,
                "gap_duration": 0,
                "missing_messages": 0,
                "action_type": "REDIRECT",
                "target_gateway_id": None,
                "trigger_condition": (f"自时隙 {row['over_limit_slot']} 起所有备用网关"
                                       "均无法在上限内承接"),
                "expected_gap_closure": 0,
                "feasible": False,
                "reason_code": row["status"],
            })
            seen.add((inst.instrument_id, "REDIRECT"))

    actions.sort(key=lambda row: (-row["importance"], -row["gap_duration"],
                                  row["instrument_id"]))
    for index, row in enumerate(actions, start=1):
        row["sequence_no"] = index
    return actions

