"""参数修订后的动作依赖闭包、局部重算与全量比对。

依赖图（动作依赖闭包）：

    被修改参数 joint:<J>:torque_limit_fp
        └─ 直接依赖：所有引用关节 J 的动作
              └─ 规则依赖：与闭包动作同属一条互斥规则的其它动作
                    └─ 时刻展开：闭包动作的自然生效窗口 [start, start+duration)

时间递推闭包：每个时刻的角度/疲劳/保护/顺延队列依赖上一时刻状态，因此局部重算的实际
重放区间为 ``[首个受影响时刻 t0, horizon)``，边界状态取自基线账目 ``t0-1`` 的运行时快照；
``t < t0`` 的账目沿用基线（新参数在该前缀不参与任何计算）。最后把局部结果与修订后全量
重算逐时刻、逐关节比对。
"""

from __future__ import annotations

from typing import Any

from .config import Config
from .engine import Simulation

JOINT_FIELDS = [
    "angle_fp", "fatigue_fp", "action_torque_fp", "fatigue_contrib_fp",
    "demand_fp", "applied_fp", "protection_code",
]

FIELD_LABELS = {
    "angle_fp": "关节角度（定点）",
    "fatigue_fp": "疲劳度（定点）",
    "action_torque_fp": "动作叠加力矩",
    "fatigue_contrib_fp": "疲劳附加力矩",
    "demand_fp": "受力需求（越限判定值）",
    "applied_fp": "保护后实际输出力矩",
    "protection_code": "保护动作编码",
}


class DependencyClosure:
    def __init__(self, joint_id: str):
        self.joint_id = joint_id
        self.affected_actions: set[str] = set()
        self.edge_reasons: dict[str, list[str]] = {}
        self.closure_ticks: dict[int, list[str]] = {}
        self.action_closure_ticks: list[int] = []
        self.recompute_ticks: list[int] = []
        self.first_tick: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "modified_parameter": f"joint:{self.joint_id}:torque_limit_fp",
            "affected_actions": sorted(self.affected_actions),
            "action_dependency_paths": self.edge_reasons,
            "action_closure_ticks": self.action_closure_ticks,
            "closure_ticks": [
                {"t": t, "reasons": self.closure_ticks[t]}
                for t in sorted(self.closure_ticks)
            ],
            "first_closure_tick": self.first_tick,
            "recompute_ticks": self.recompute_ticks,
            "recompute_reason": (
                "动作闭包最早时刻 t0 之后，角度/疲劳/保护锁存/顺延队列沿时刻递推，"
                "故按时间展开闭包重放 [t0, horizon)；t<t0 前缀沿用基线且不受新上限影响"
            ),
        }


def build_joint_limit_closure(config: Config, joint_id: str) -> DependencyClosure:
    if joint_id not in {j.id for j in config.joints}:
        raise KeyError(f"待修订关节不存在: {joint_id}")
    closure = DependencyClosure(joint_id)

    direct = [a for a in config.actions if a.joint == joint_id]
    for action in direct:
        closure.affected_actions.add(action.id)
        closure.edge_reasons.setdefault(action.id, []).append(
            f"直接依赖：动作 `{action.id}`（{action.name}）引用被修改关节 `{joint_id}`")

    # 沿互斥规则扩展动作依赖闭包（共享裁决上下文）
    changed = True
    while changed:
        changed = False
        for rule in config.mutex_rules:
            members = set(rule.actions)
            if members & closure.affected_actions:
                for member in rule.actions:
                    if member not in closure.affected_actions:
                        closure.affected_actions.add(member)
                        changed = True
                        closure.edge_reasons.setdefault(member, []).append(
                            f"规则依赖：与闭包动作同属互斥规则 `{rule.id}`《{rule.name}》，"
                            f"裁决顺序/顺延相互影响")

    action_by_id = {a.id: a for a in config.actions}
    for action_id in sorted(closure.affected_actions):
        action = action_by_id[action_id]
        for t in range(action.start, action.start + action.duration):
            reason = f"动作 `{action_id}`（{action.name}）生效窗口 [{action.start},{action.start + action.duration})"
            closure.closure_ticks.setdefault(t, []).append(reason)

    if closure.closure_ticks:
        closure.first_tick = min(closure.closure_ticks)
        closure.action_closure_ticks = sorted(closure.closure_ticks)
        closure.recompute_ticks = list(range(closure.first_tick, config.horizon))
        for t in closure.recompute_ticks:
            if t not in closure.closure_ticks:
                closure.closure_ticks.setdefault(t, []).append(
                    f"时间递推闭包：t={t} 的状态继承自 t={t - 1} 的疲劳/角度/保护/顺延状态")
    return closure


def run_full(config: Config) -> dict[str, Any]:
    sim = Simulation(config).run_all()
    return {
        "ticks": sim.ticks,
        "events": sim.events,
        "decisions": sim.decisions,
    }


def run_local_recompute(config_revised: Config, baseline_record: dict[str, Any],
                         closure: DependencyClosure) -> dict[str, Any]:
    """仅重算 ``closure.recompute_ticks`` 区间，边界状态恢复自基线 t0-1 运行时快照。"""
    if closure.first_tick is None:
        return {"ticks": list(baseline_record["ticks"]),
                "events": list(baseline_record.get("events", [])),
                "decisions": list(baseline_record.get("decisions", []))}
    t0 = closure.first_tick
    sim = Simulation(config_revised)

    if t0 > 0:
        boundary_tick = baseline_record["ticks"][t0 - 1]
        for jid, row in boundary_tick["joints"].items():
            sim.state[jid] = {"angle": int(row["angle_fp"]), "fatigue": int(row["fatigue_fp"])}
        runtime = boundary_tick.get("runtime", {})
        sim.protect_until = {k: int(v) for k, v in runtime.get("protection_until", {}).items()}
        sim.deferred = [dict(item) for item in runtime.get("deferred", [])]

    sim.run_range(t0, config_revised.horizon)

    prefix_ticks = [tick for tick in baseline_record["ticks"] if tick["t"] < t0]
    prefix_events = [e for e in baseline_record.get("events", []) if e["t"] < t0]
    prefix_decisions = [d for d in baseline_record.get("decisions", []) if d["t"] < t0]
    return {
        "ticks": prefix_ticks + sim.ticks,
        "events": prefix_events + sim.events,
        "decisions": prefix_decisions + sim.decisions,
        "recomputed_ticks": list(sorted(tick["t"] for tick in sim.ticks)),
    }


def explain_divergence(t: int, joint_id: str, field: str, reference_ticks: list[dict[str, Any]]) -> str:
    tick = next((row for row in reference_ticks if row["t"] == t), None)
    if tick is None:
        return f"时刻 {t} 缺少账目行"
    joint_row = tick["joints"].get(joint_id, {})
    seq = [item for item in tick.get("execution_sequence", []) if item["joint"] == joint_id]
    if seq:
        actions_desc = "、".join(
            f"{item['action_id']}（{item['action_name']}，priority={item['priority']}"
            + (f"，顺延自 t={item['deferred_from']}" if item.get("deferred_from") is not None else "")
            + "）"
            for item in seq)
        action_phase = f"该时刻生效动作：{actions_desc}"
    else:
        decisions = [d for d in tick.get("decisions", []) if d["joint"] == joint_id]
        suppressed = [d for d in decisions if d["outcome"] in ("suppressed", "deferred")]
        if suppressed:
            action_phase = "该时刻候选动作均被裁决处理：" + "、".join(
                f"{d['action_id']}->{d['outcome']}" for d in suppressed)
        else:
            action_phase = "该时刻无动作作用于该关节"
    phase = joint_row.get("fatigue_phase", "unknown")
    phase_text = {"accumulate": "疲劳积累阶段", "recover": "疲劳恢复阶段", "steady": "疲劳平稳阶段"}.get(phase, phase)
    return (f"t={t}、关节 `{joint_id}` 的字段 `{field}`（{FIELD_LABELS.get(field, field)}）出现分歧；"
            f"{action_phase}；疲劳处于{phase_text}"
            f"（fatigue_start={joint_row.get('fatigue_start_fp')} -> fatigue_end={joint_row.get('fatigue_fp')}，"
            f"疲劳附加={joint_row.get('fatigue_contrib_fp')}）")


def compare_accounts(local: dict[str, Any], full: dict[str, Any],
                     max_diffs: int = 100) -> dict[str, Any]:
    """逐时刻、逐关节比对局部重算与全量重算账目。"""
    local_ticks = {row["t"]: row for row in local["ticks"]}
    full_ticks = {row["t"]: row for row in full["ticks"]}
    diffs: list[dict[str, Any]] = []
    compared_cells = 0

    for t in sorted(set(local_ticks) | set(full_ticks)):
        lt = local_ticks.get(t)
        ft = full_ticks.get(t)
        if lt is None or ft is None:
            diffs.append({"t": t, "joint": None, "field": "tick_presence",
                          "local": "missing" if lt is None else "present",
                          "full": "missing" if ft is None else "present",
                          "reason": explain_divergence(t, "-", "tick_presence", full["ticks"]) if ft else ""})
            continue
        joint_ids = sorted(set(lt["joints"]) | set(ft["joints"]))
        for jid in joint_ids:
            lj = lt["joints"].get(jid)
            fj = ft["joints"].get(jid)
            if lj is None or fj is None:
                diffs.append({"t": t, "joint": jid, "field": "joint_presence",
                              "local": "missing" if lj is None else "present",
                              "full": "missing" if fj is None else "present",
                              "reason": explain_divergence(t, jid, "joint_presence", full["ticks"])})
                continue
            compared_cells += 1
            for field in JOINT_FIELDS:
                lv = lj.get(field)
                fv = fj.get(field)
                if lv != fv:
                    diffs.append({
                        "t": t, "joint": jid, "field": field,
                        "field_label": FIELD_LABELS.get(field, field),
                        "local": lv, "full": fv,
                        "reason": explain_divergence(t, jid, field, full["ticks"]),
                    })
                    if len(diffs) >= max_diffs:
                        break
            if len(diffs) >= max_diffs:
                break
        if len(diffs) >= max_diffs:
            break

    event_sig_local = sorted((e["t"], e["joint"], e["demand_fp"], e["applied_fp"], e["protection_code"])
                             for e in local.get("events", []))
    event_sig_full = sorted((e["t"], e["joint"], e["demand_fp"], e["applied_fp"], e["protection_code"])
                            for e in full.get("events", []))
    events_consistent = event_sig_local == event_sig_full

    first = diffs[0] if diffs else None
    return {
        "consistent": not diffs and events_consistent,
        "joint_cells_compared": compared_cells,
        "tick_count_local": len(local_ticks),
        "tick_count_full": len(full_ticks),
        "diff_count": len(diffs),
        "events_consistent": events_consistent,
        "first_divergence": first,
        "first_divergence_summary": (
            None if first is None
            else f"首个分歧：时刻 t={first['t']}，关节 {first['joint']}，字段 {first['field']} "
                 f"（局部={first['local']}，全量={first['full']}）"
        ),
        "divergence_explanation": first["reason"] if first else None,
        "diffs": diffs,
    }
