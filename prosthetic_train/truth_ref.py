"""独立参考真值实现。

生成器用本模块产出 ``truth.json``（已知力矩/角度真值清单）。它与 :mod:`prosthetic_train.engine`
实现同一套书面规格（``SPEC.md``），但采用独立的过程式写法与局部变量，不调用引擎代码，
以便交叉核对引擎账目。验收时 ``verify-truth`` 会把引擎记录与本真值逐时刻、逐关节做整数相等比对。
"""

from __future__ import annotations

from typing import Any

from . import TRUTH_FORMAT
from .config import Config
from .fp import clamp_int


def reference_run(config: Config) -> dict[str, Any]:
    q = config.scale
    horizon = config.horizon
    joint_ids = [j.id for j in config.joints]
    joints = {j.id: j for j in config.joints}
    actions_by_id = {a.id: a for a in config.actions}

    angle = {jid: joints[jid].angle_init_fp for jid in joint_ids}
    fatigue = {jid: 0 for jid in joint_ids}
    protect_until: dict[str, int] = {}
    protect_code: dict[str, str] = {}
    deferred: list[dict[str, int | str]] = []

    truth_ticks: list[dict[str, Any]] = []
    truth_events: list[dict[str, Any]] = []
    truth_decisions: list[dict[str, Any]] = []

    for t in range(horizon):
        # ---- 候选实例：自然发生 + 顺延重试 ----
        candidates: list[dict[str, Any]] = []
        for action in config.actions:
            if action.start <= t < action.start + action.duration:
                candidates.append({"uid": f"{action.id}@{t}", "aid": action.id,
                                   "kind": "natural", "origin": t, "retries": 0})
        for item in deferred:
            aid = str(item["action_id"])
            origin = int(item["origin"])
            retries = int(item["retries"])
            candidates.append({"uid": f"{aid}@{origin}->@{t}", "aid": aid,
                               "kind": "deferred", "origin": origin, "retries": retries})
        deferred = []

        # ---- 按关节分组、按优先级排序、互斥裁决 ----
        grouped: dict[str, list[dict[str, Any]]] = {}
        for cand in candidates:
            jid = actions_by_id[cand["aid"]].joint
            grouped.setdefault(jid, []).append(cand)

        accepted_all: list[dict[str, Any]] = []
        for jid in sorted(grouped):
            group = sorted(grouped[jid], key=lambda c: (actions_by_id[c["aid"]].priority, c["aid"], c["uid"]))
            accepted_here: list[dict[str, Any]] = []
            for cand in group:
                rule_hit = None
                winner_hit = None
                for rule in config.mutex_rules:
                    members = set(rule.actions)
                    if cand["aid"] in members:
                        for winner in accepted_here:
                            if winner["aid"] in members:
                                rule_hit = rule
                                winner_hit = winner
                                break
                    if rule_hit is not None:
                        break
                if rule_hit is None:
                    accepted_here.append(cand)
                    truth_decisions.append({
                        "t": t, "action_id": cand["aid"], "joint": jid,
                        "outcome": "executed", "order": None,
                        "provenance": cand["kind"],
                        "deferred_from": cand["origin"] if cand["kind"] == "deferred" else None,
                    })
                    continue
                rule = rule_hit
                if rule.on_conflict == "defer" and cand["retries"] < rule.max_defer:
                    new_retries = cand["retries"] + 1
                    deferred.append({"action_id": cand["aid"], "origin": cand["origin"],
                                     "retries": new_retries})
                    truth_decisions.append({
                        "t": t, "action_id": cand["aid"], "joint": jid,
                        "outcome": "deferred", "order": None,
                        "provenance": cand["kind"], "deferred_from": cand["origin"],
                        "basis_rule_id": rule.id, "defer_count": new_retries,
                    })
                else:
                    truth_decisions.append({
                        "t": t, "action_id": cand["aid"], "joint": jid,
                        "outcome": "suppressed", "order": None,
                        "provenance": cand["kind"],
                        "deferred_from": cand["origin"] if cand["kind"] == "deferred" else None,
                        "basis_rule_id": rule.id,
                    })
            accepted_all.extend(accepted_here)

        accepted_all.sort(key=lambda c: (actions_by_id[c["aid"]].priority, c["aid"], c["uid"]))
        for order, cand in enumerate(accepted_all, start=1):
            for decision in truth_decisions:
                if (decision["t"] == t and decision["action_id"] == cand["aid"]
                        and decision["outcome"] == "executed" and decision["order"] is None):
                    decision["order"] = order
                    break

        exec_by_joint: dict[str, list[dict[str, Any]]] = {jid: [] for jid in joint_ids}
        for cand in accepted_all:
            exec_by_joint[actions_by_id[cand["aid"]].joint].append(cand)

        # ---- 逐关节整数定点记账 ----
        joint_truth: dict[str, Any] = {}
        for jid in joint_ids:
            joint = joints[jid]
            execs = exec_by_joint[jid]
            action_torque = sum(actions_by_id[c["aid"]].torque_fp for c in execs)
            angle_delta = sum(actions_by_id[c["aid"]].angle_delta_fp for c in execs)
            fatigue_gain = sum(actions_by_id[c["aid"]].fatigue_gain_fp for c in execs)
            fatigue_contrib = fatigue[jid] * joint.fatigue_coeff_fp // q
            demand = action_torque + fatigue_contrib

            code = None
            policy = None
            if demand > joint.safety_torque_fp:
                policy = config.protection_for_level(joint.level)
                code = policy.code
                protect_until[jid] = t + policy.cooldown_ticks
                protect_code[jid] = policy.code
                verdict = _reference_attribution(actions_by_id, execs, action_torque,
                                                 fatigue_contrib, demand, joint.safety_torque_fp)
                truth_events.append({
                    "event_id": f"E{t:02d}-{jid}", "t": t, "joint": jid,
                    "level": joint.level, "demand_fp": demand,
                    "safety_fp": joint.safety_torque_fp, "limit_fp": joint.torque_limit_fp,
                    "applied_fp": None,  # 下方计算后回填
                    "protection_code": code, "verdict": verdict,
                    "source_action_ids": [c["aid"] for c in sorted(
                        execs, key=lambda c: actions_by_id[c["aid"]].priority)],
                    "fatigue_contrib_fp": fatigue_contrib,
                    "fatigue_level_fp": fatigue[jid],
                })
            elif jid in protect_until and t <= protect_until[jid]:
                code = protect_code.get(jid)
                policy = next((p for p in config.protection.values() if p.code == code),
                              config.protection_for_level(joint.level))

            cap = joint.torque_limit_fp
            if policy is not None:
                if policy.cap_mode == "zero":
                    prot_cap = 0
                elif policy.cap_mode == "hard_limit":
                    prot_cap = joint.torque_limit_fp
                elif policy.cap_mode == "safety_limit":
                    prot_cap = joint.safety_torque_fp
                else:
                    prot_cap = demand * policy.ratio_fp // q
                cap = min(cap, prot_cap)
            applied = min(demand, cap)
            if truth_events and truth_events[-1]["event_id"] == f"E{t:02d}-{jid}":
                truth_events[-1]["applied_fp"] = applied

            raw_angle = angle[jid] + angle_delta
            angle[jid] = clamp_int(raw_angle, joint.angle_min_fp, joint.angle_max_fp)
            if execs:
                fatigue[jid] = min(config.max_fatigue_fp, fatigue[jid] + fatigue_gain)
            else:
                fatigue[jid] = max(0, fatigue[jid] - joint.recovery_rate_fp)

            joint_truth[jid] = {
                "angle_fp": angle[jid],
                "fatigue_fp": fatigue[jid],
                "action_torque_fp": action_torque,
                "fatigue_contrib_fp": fatigue_contrib,
                "demand_fp": demand,
                "applied_fp": applied,
                "protection_code": code,
            }
        truth_ticks.append({"t": t, "joints": joint_truth})

    return {
        "format": TRUTH_FORMAT,
        "scale": q,
        "horizon": horizon,
        "ticks": truth_ticks,
        "events": truth_events,
        "decisions": truth_decisions,
    }


def _reference_attribution(actions_by_id: dict[str, Any], execs: list[dict[str, Any]],
                           action_torque: int, fatigue_contrib: int, demand: int,
                           safety: int) -> str:
    max_single = max((actions_by_id[c["aid"]].torque_fp for c in execs), default=0)
    if max_single > safety:
        return "action_setting_over_limit"
    if action_torque == 0:
        return "fatigue_only"
    if action_torque <= safety and fatigue_contrib > 0:
        return "fatigue_assisted" if len(execs) == 1 else "overlay_plus_fatigue"
    if len(execs) >= 2:
        return "multi_action_overlay"
    return "single_action_mixed"


def compare_record_to_truth(record: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    """把引擎记录与真值清单逐时刻、逐关节做整数相等比对。"""
    mismatches: list[dict[str, Any]] = []
    compare_fields = ["angle_fp", "fatigue_fp", "action_torque_fp", "fatigue_contrib_fp",
                      "demand_fp", "applied_fp", "protection_code"]
    rec_ticks = {row["t"]: row for row in record["ticks"]}
    for truth_tick in truth["ticks"]:
        t = truth_tick["t"]
        rec_tick = rec_ticks.get(t)
        if rec_tick is None:
            mismatches.append({"t": t, "joint": None, "field": "tick",
                               "engine": None, "truth": "missing"})
            continue
        for jid, truth_joint in truth_tick["joints"].items():
            rec_joint = rec_tick["joints"].get(jid)
            if rec_joint is None:
                mismatches.append({"t": t, "joint": jid, "field": "joint",
                                   "engine": None, "truth": "missing"})
                continue
            for field in compare_fields:
                engine_value = rec_joint.get(field)
                truth_value = truth_joint.get(field)
                if engine_value != truth_value:
                    mismatches.append({"t": t, "joint": jid, "field": field,
                                        "engine": engine_value, "truth": truth_value})
    # 事件（时刻/关节/需求/实际输出/保护码/归因结论）
    rec_events = {(e["t"], e["joint"]): e for e in record.get("events", [])}
    for te in truth["events"]:
        re_event = rec_events.get((te["t"], te["joint"]))
        if re_event is None:
            mismatches.append({"t": te["t"], "joint": te["joint"], "field": "event",
                               "engine": None, "truth": te["event_id"]})
            continue
        for field in ("demand_fp", "applied_fp", "protection_code"):
            if re_event.get(field) != te.get(field):
                mismatches.append({"t": te["t"], "joint": te["joint"], "field": f"event.{field}",
                                    "engine": re_event.get(field), "truth": te.get(field)})
        if re_event.get("attribution", {}).get("verdict") != te["verdict"]:
            mismatches.append({"t": te["t"], "joint": te["joint"], "field": "event.verdict",
                               "engine": re_event.get("attribution", {}).get("verdict"),
                               "truth": te["verdict"]})
    # 裁决结论签名
    rec_dec = {(d["t"], d["action_id"], d["outcome"], d.get("order")): d
               for d in record.get("decisions", [])}
    for td in truth["decisions"]:
        key = (td["t"], td["action_id"], td["outcome"], td.get("order"))
        if key not in rec_dec:
            mismatches.append({"t": td["t"], "joint": td["joint"], "field": "decision",
                               "engine": None,
                               "truth": f"{td['action_id']}:{td['outcome']}:{td.get('order')}"})
    return {
        "consistent": not mismatches,
        "mismatch_count": len(mismatches),
        "first_mismatch": mismatches[0] if mismatches else None,
        "mismatches": mismatches[:50],
        "compared_ticks": len(truth["ticks"]),
        "compared_joint_cells": sum(len(tk["joints"]) for tk in truth["ticks"]),
    }
