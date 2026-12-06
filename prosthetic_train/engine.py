"""逐时刻整数定点推演引擎。

语义契约（与 ``truth_ref.py`` 独立参考实现保持同一规格，见 ``SPEC.md``）：

1. 逻辑时刻 ``t = 0 .. horizon-1``；动作在 ``[start, start+duration)`` 的每个时刻产生一个自然发生实例。
2. 同一时刻、同一关节的候选实例按 ``priority`` 升序（数值越小优先级越高；优先级全局唯一）排序；
   互斥规则命中时，低优先级实例按规则策略被 ``suppressed``（压制）或 ``deferred``（顺延到下一时刻重试，
   超过 ``max_defer`` 预算后压制）。
3. 通过裁决的实例构成该时刻唯一执行序列（跨关节按优先级统一排序）。
4. 关节受力（整数定点）：
   ``action_torque = Σ 已执行实例 torque_fp``（同关节叠加，均为正幅值）；
   ``fatigue_contrib = floor(fatigue_start * fatigue_coeff_fp / SCALE)``；
   ``demand = action_torque + fatigue_contrib``（越安全阈值判定值）；
   ``applied = min(demand, 力矩上限, 保护上限)``（保护动作生效后的实际输出）。
5. 角度：``angle_end = clamp(angle_start + Σ angle_delta_fp, angle_min, angle_max)``。
6. 疲劳：有关节已执行实例则 ``fatigue_end = min(max_fatigue, fatigue_start + Σ gain)``，
   否则 ``fatigue_end = max(0, fatigue_start - recovery_rate_fp)``。
7. ``demand > safety_torque_fp`` 即异常受力事件，按关节派生层级取保护策略；
   事件归因使用反事实分解：去掉疲劳后的动作叠加值是否仍越限，以区分动作设定/叠加/疲劳。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import Action, Config, Joint, MutexRule, ProtectionPolicy
from .fp import clamp_int


class SimulatedCrash(RuntimeError):
    """验收用：在指定时刻完成检查点后模拟进程崩溃。"""


@dataclass
class Candidate:
    uid: str
    action: Action
    kind: str  # natural | deferred
    origin: int
    retries: int


class Simulation:
    def __init__(self, config: Config):
        self.cfg = config
        self.scale = config.scale
        self.joint_order = [joint.id for joint in config.joints]
        self.joints: dict[str, Joint] = {j.id: j for j in config.joints}
        self.state: dict[str, dict[str, int]] = {
            j.id: {"angle": j.angle_init_fp, "fatigue": 0} for j in config.joints
        }
        self.protect_until: dict[str, int] = {}
        self.protect_policy_code: dict[str, str] = {}
        self.deferred: list[dict[str, int | str]] = []
        self.ticks: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.crash_after: int | None = None
        self._on_tick = None

    # ------------------------------------------------------------------ run
    def run_all(self, crash_after: int | None = None, on_tick=None) -> "Simulation":
        self.crash_after = crash_after
        self._on_tick = on_tick
        self.run_range(0, self.cfg.horizon)
        return self

    def run_range(self, start: int, end: int) -> None:
        for tick in range(start, end):
            self.step(tick)
            if self._on_tick is not None:
                self._on_tick(self, tick)
            if self.crash_after is not None and tick == self.crash_after:
                raise SimulatedCrash(f"模拟崩溃于时刻 {tick}（检查点已写入）")

    # ------------------------------------------------------------- checkpoint
    def export_checkpoint(self, last_complete_tick: int) -> dict[str, Any]:
        return {
            "format": "prosthetic-train-checkpoint/v1",
            "horizon": self.cfg.horizon,
            "last_complete_tick": last_complete_tick,
            "state": {jid: dict(values) for jid, values in self.state.items()},
            "protection_until": dict(self.protect_until),
            "protection_policy_code": dict(self.protect_policy_code),
            "deferred": [dict(item) for item in self.deferred],
            "ticks": self.ticks,
            "events": self.events,
            "decisions": self.decisions,
        }

    def restore_checkpoint(self, checkpoint: dict[str, Any]) -> int:
        self.state = {jid: {"angle": int(v["angle"]), "fatigue": int(v["fatigue"])}
                      for jid, v in checkpoint["state"].items()}
        self.protect_until = {k: int(v) for k, v in checkpoint.get("protection_until", {}).items()}
        self.protect_policy_code = dict(checkpoint.get("protection_policy_code", {}))
        self.deferred = [dict(item) for item in checkpoint.get("deferred", [])]
        self.ticks = list(checkpoint.get("ticks", []))
        self.events = list(checkpoint.get("events", []))
        self.decisions = list(checkpoint.get("decisions", []))
        return int(checkpoint["last_complete_tick"]) + 1

    # ------------------------------------------------------------------ step
    def step(self, tick: int) -> dict[str, Any]:
        candidates = self._build_candidates(tick)
        executed, decisions_t = self._arbitrate(tick, candidates)

        seq_items: list[dict[str, Any]] = []
        for order, cand in enumerate(executed, start=1):
            action = cand.action
            seq_items.append({
                "order": order,
                "occurrence_id": cand.uid,
                "action_id": action.id,
                "action_name": action.name,
                "joint": action.joint,
                "priority": action.priority,
                "torque_fp": action.torque_fp,
                "torque_sign": action.torque_sign,
                "angle_delta_fp": action.angle_delta_fp,
                "fatigue_gain_fp": action.fatigue_gain_fp,
                "provenance": cand.kind,
                "deferred_from": cand.origin if cand.kind == "deferred" else None,
                "defer_count": cand.retries,
            })
            decisions_t.append({
                "t": tick,
                "action_id": action.id,
                "action_name": action.name,
                "joint": action.joint,
                "priority": action.priority,
                "occurrence_id": cand.uid,
                "outcome": "executed",
                "order": order,
                "provenance": cand.kind,
                "deferred_from": cand.origin if cand.kind == "deferred" else None,
                "reason": f"优先级 {action.priority} 排序生效，进入唯一执行序列第 {order} 位",
                "basis_rule_id": None,
            })

        exec_by_joint: dict[str, list[Candidate]] = {jid: [] for jid in self.joint_order}
        for cand in executed:
            exec_by_joint[cand.action.joint].append(cand)

        joint_rows: dict[str, dict[str, Any]] = {}
        tick_event_ids: list[str] = []
        for jid in self.joint_order:
            row, event = self._account_joint(tick, jid, exec_by_joint[jid])
            joint_rows[jid] = row
            if event is not None:
                self.events.append(event)
                tick_event_ids.append(event["event_id"])

        tick_record = {
            "t": tick,
            "joints": joint_rows,
            "execution_sequence": seq_items,
            "decisions": sorted(decisions_t, key=lambda d: (
                0 if d["outcome"] == "executed" else 1,
                d["priority"], d["action_id"], d["occurrence_id"])),
            "event_ids": tick_event_ids,
            "runtime": {
                "deferred": [dict(item) for item in self.deferred],
                "protection_until": dict(self.protect_until),
            },
        }
        self.ticks.append(tick_record)
        self.decisions.extend(tick_record["decisions"])
        return tick_record

    def _build_candidates(self, tick: int) -> list[Candidate]:
        candidates: list[Candidate] = []
        for action in self.cfg.actions:
            if action.start <= tick < action.start + action.duration:
                candidates.append(Candidate(
                    uid=f"{action.id}@{tick}", action=action,
                    kind="natural", origin=tick, retries=0))
        surviving: list[dict[str, int | str]] = []
        for item in self.deferred:
            action_id = str(item["action_id"])
            origin = int(item["origin"])
            retries = int(item["retries"])
            action = self.cfg.action(action_id)
            candidates.append(Candidate(
                uid=f"{action_id}@{origin}->@{tick}", action=action,
                kind="deferred", origin=origin, retries=retries))
            surviving.append(item)  # 裁决后决定保留或移除
        # deferred 队列在裁决阶段重建
        self.deferred = []
        return candidates

    def _arbitrate(self, tick: int, candidates: list[Candidate]) -> tuple[list[Candidate], list[dict[str, Any]]]:
        decisions: list[dict[str, Any]] = []
        executed: list[Candidate] = []
        by_joint: dict[str, list[Candidate]] = {}
        for cand in candidates:
            by_joint.setdefault(cand.action.joint, []).append(cand)

        for jid in sorted(by_joint):
            group = sorted(by_joint[jid], key=lambda c: (c.action.priority, c.action.id, c.uid))
            accepted: list[Candidate] = []
            for cand in group:
                conflict = self._find_conflict(cand, accepted)
                if conflict is None:
                    accepted.append(cand)
                    continue
                rule, winner = conflict
                loser_p = cand.action.priority
                winner_p = winner.action.priority
                basis = (f"互斥规则 {rule.id}《{rule.name}》：{cand.action.id}(priority={loser_p}) "
                         f"与已生效动作 {winner.action.id}(priority={winner_p}) 同属规则成员，"
                         f"按优先级 {winner_p} < {loser_p} 优先")
                if rule.on_conflict == "defer" and cand.retries < rule.max_defer:
                    new_retries = cand.retries + 1
                    self.deferred.append({
                        "action_id": cand.action.id,
                        "origin": cand.origin,
                        "retries": new_retries,
                    })
                    decisions.append({
                        "t": tick,
                        "action_id": cand.action.id,
                        "action_name": cand.action.name,
                        "joint": jid,
                        "priority": loser_p,
                        "occurrence_id": cand.uid,
                        "outcome": "deferred",
                        "order": None,
                        "provenance": cand.kind,
                        "deferred_from": cand.origin,
                        "reason": (f"{basis}；策略 defer 且顺延预算 {new_retries}/{rule.max_defer}，"
                                   f"该实例顺延至时刻 {tick + 1} 重试"),
                        "basis_rule_id": rule.id,
                    })
                else:
                    reason = basis
                    if rule.on_conflict == "defer":
                        reason += f"；顺延预算 {rule.max_defer} 次已耗尽，压制该实例"
                    else:
                        reason += "；策略 suppress，该实例本时刻不执行"
                    decisions.append({
                        "t": tick,
                        "action_id": cand.action.id,
                        "action_name": cand.action.name,
                        "joint": jid,
                        "priority": loser_p,
                        "occurrence_id": cand.uid,
                        "outcome": "suppressed",
                        "order": None,
                        "provenance": cand.kind,
                        "deferred_from": cand.origin if cand.kind == "deferred" else None,
                        "reason": reason,
                        "basis_rule_id": rule.id,
                    })
            executed.extend(accepted)

        executed.sort(key=lambda c: (c.action.priority, c.action.id, c.uid))
        return executed, decisions

    def _find_conflict(self, cand: Candidate, accepted: list[Candidate]
                       ) -> tuple[MutexRule, Candidate] | None:
        for rule in self.cfg.mutex_rules:
            members = set(rule.actions)
            if cand.action.id not in members:
                continue
            for winner in accepted:
                if winner.action.id in members:
                    return rule, winner
        return None

    # ------------------------------------------------------------- accounting
    def _account_joint(self, tick: int, jid: str, execs: list[Candidate]
                       ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        joint = self.joints[jid]
        prev = self.state[jid]
        angle_start = prev["angle"]
        fatigue_start = prev["fatigue"]

        action_torque = sum(c.action.torque_fp for c in execs)
        angle_delta = sum(c.action.angle_delta_fp for c in execs)
        fatigue_gain = sum(c.action.fatigue_gain_fp for c in execs)
        fatigue_contrib = fatigue_start * joint.fatigue_coeff_fp // self.scale
        demand = action_torque + fatigue_contrib

        event = None
        protection_code = None
        protection_active = False
        policy: ProtectionPolicy | None = None

        exceeds = demand > joint.safety_torque_fp
        if exceeds:
            policy = self.cfg.protection_for_level(joint.level)
            protection_code = policy.code
            protection_active = True
            self.protect_until[jid] = tick + policy.cooldown_ticks
            self.protect_policy_code[jid] = policy.code
            attribution = self._attribute(joint, execs, action_torque, fatigue_contrib, demand)
            event = {
                "event_id": f"E{tick:02d}-{jid}",
                "t": tick,
                "joint": jid,
                "joint_name": joint.name,
                "level": joint.level,
                "demand_fp": demand,
                "safety_fp": joint.safety_torque_fp,
                "limit_fp": joint.torque_limit_fp,
                "excess_over_safety_fp": demand - joint.safety_torque_fp,
                "hard_limit_breach": demand > joint.torque_limit_fp,
                "action_torque_fp": action_torque,
                "fatigue_contrib_fp": fatigue_contrib,
                "fatigue_level_fp": fatigue_start,
                "source_action_ids": [c.action.id for c in sorted(execs, key=lambda c: c.action.priority)],
                "source_actions": [
                    {"action_id": c.action.id, "action_name": c.action.name,
                     "priority": c.action.priority, "torque_fp": c.action.torque_fp,
                     "provenance": c.kind, "deferred_from": c.origin if c.kind == "deferred" else None}
                    for c in sorted(execs, key=lambda c: c.action.priority)
                ],
                "attribution": attribution,
                "protection_code": policy.code,
                "protection_label": policy.label,
                "protection_cap_mode": policy.cap_mode,
            }
        elif jid in self.protect_until and tick <= self.protect_until[jid]:
            code = self.protect_policy_code.get(jid)
            policy = self._policy_by_code(code) if code else self.cfg.protection_for_level(joint.level)
            protection_code = policy.code
            protection_active = True

        cap = joint.torque_limit_fp
        if protection_active and policy is not None:
            cap = min(cap, self._policy_cap(policy, demand, joint))
        applied = min(demand, cap)

        angle_raw = angle_start + angle_delta
        angle_end = clamp_int(angle_raw, joint.angle_min_fp, joint.angle_max_fp)
        if execs:
            fatigue_end = min(self.cfg.max_fatigue_fp, fatigue_start + fatigue_gain)
        else:
            fatigue_end = max(0, fatigue_start - joint.recovery_rate_fp)
        self.state[jid] = {"angle": angle_end, "fatigue": fatigue_end}

        row = {
            "angle_fp": angle_end,
            "angle_raw_fp": angle_raw,
            "angle_clamped": angle_raw != angle_end,
            "fatigue_fp": fatigue_end,
            "fatigue_start_fp": fatigue_start,
            "fatigue_phase": "accumulate" if bool(execs) else ("recover" if fatigue_end < fatigue_start else "steady"),
            "action_torque_fp": action_torque,
            "fatigue_contrib_fp": fatigue_contrib,
            "demand_fp": demand,
            "limit_fp": joint.torque_limit_fp,
            "safety_fp": joint.safety_torque_fp,
            "applied_fp": applied,
            "protection_code": protection_code,
            "protection_active": protection_active,
        }
        if event is not None:
            event["applied_fp"] = applied
        return row, event

    def _policy_by_code(self, code: str | None) -> ProtectionPolicy | None:
        if not code:
            return None
        for policy in self.cfg.protection.values():
            if policy.code == code:
                return policy
        return None

    def _policy_cap(self, policy: ProtectionPolicy, demand: int, joint: Joint) -> int:
        if policy.cap_mode == "zero":
            return 0
        if policy.cap_mode == "hard_limit":
            return joint.torque_limit_fp
        if policy.cap_mode == "safety_limit":
            return joint.safety_torque_fp
        if policy.cap_mode == "ratio":
            return demand * policy.ratio_fp // self.scale
        return joint.torque_limit_fp

    def _attribute(self, joint: Joint, execs: list[Candidate], action_torque: int,
                   fatigue_contrib: int, demand: int) -> dict[str, Any]:
        safety = joint.safety_torque_fp
        q = self.scale

        def nm(value_fp: int) -> str:
            return f"{value_fp / q:.3f} N·m"

        max_single = max((c.action.torque_fp for c in execs), default=0)
        culprit = next((c.action.id for c in execs if c.action.torque_fp > safety), None)
        fatigue_share_bp = fatigue_contrib * 10000 // demand if demand > 0 else 0
        action_share_bp = action_torque * 10000 // demand if demand > 0 else 0
        crosses_without_fatigue = action_torque > safety

        if culprit is not None:
            verdict = "action_setting_over_limit"
            basis = (f"动作 `{culprit}` 的单点力矩 {nm(max_single)}（定点 {max_single}）已单独超过"
                     f"安全阈值 {nm(safety)}（定点 {safety}），"
                     f"属于动作力矩设定不当；叠加动作与疲劳贡献为次要因素")
        elif action_torque == 0:
            verdict = "fatigue_only"
            basis = (f"本时刻无生效动作，越限完全来自历史疲劳累积"
                     f"（疲劳附加 {nm(fatigue_contrib)}，定点 {fatigue_contrib}）")
        elif not crosses_without_fatigue and fatigue_contrib > 0:
            verdict = "fatigue_assisted" if len(execs) == 1 else "overlay_plus_fatigue"
            primary = execs[0].action.id if len(execs) == 1 else "、".join(c.action.id for c in execs)
            basis = (f"动作叠加力矩 {nm(action_torque)}（定点 {action_torque}）未超过安全阈值 "
                     f"{nm(safety)}（定点 {safety}），但疲劳附加 {nm(fatigue_contrib)}"
                     f"（疲劳占比 {fatigue_share_bp/100:.2f}%）使总受力 {nm(demand)}"
                     f"（定点 {demand}）越过阈值；疲劳积累是临界推动因素，涉及动作 {primary}")
        elif len(execs) >= 2:
            ids = "、".join(c.action.id for c in execs)
            each_ok = all(c.action.torque_fp <= safety for c in execs)
            if each_ok:
                verdict = "multi_action_overlay"
                basis = (f"每个动作单独力矩均不超过安全阈值 {nm(safety)}（定点 {safety}），"
                         f"但 {len(execs)} 个动作叠加 {nm(action_torque)}（定点 {action_torque}）"
                         f"后越限（来源：{ids}）；疲劳附加 {nm(fatigue_contrib)}"
                         f"（占比 {fatigue_share_bp/100:.2f}%）进一步抬高负荷")
            else:
                verdict = "multi_action_overlay"
                basis = f"多动作叠加（{ids}，合计 {nm(action_torque)}）造成越限，其中含高力矩动作"
        else:
            verdict = "single_action_mixed"
            basis = f"单一动作力矩 {nm(action_torque)} 已超过安全阈值 {nm(safety)}"

        return {
            "verdict": verdict,
            "basis": basis,
            "action_share_bp": action_share_bp,
            "fatigue_share_bp": fatigue_share_bp,
            "max_single_action_fp": max_single,
            "culprit_action_id": culprit,
            "crosses_without_fatigue": crosses_without_fatigue,
        }

    # ------------------------------------------------------------- record
    def build_account(self, config_fingerprint: dict[str, str], seed: int | None,
                      extra: dict[str, Any] | None = None) -> dict[str, Any]:
        record = {
            "format": "prosthetic-train-record/v1",
            "seed": seed,
            "config_dir": self.cfg.config_dir,
            "config_fingerprint": config_fingerprint,
            "fixed_point_scale": self.scale,
            "horizon": self.cfg.horizon,
            "last_complete_tick": self.cfg.horizon - 1,
            "status": "complete",
            "structure_summary": None,
            "ticks": self.ticks,
            "events": self.events,
            "decisions": self.decisions,
            "event_count": len(self.events),
            "decision_count": len(self.decisions),
        }
        if extra:
            record.update(extra)
        return record
