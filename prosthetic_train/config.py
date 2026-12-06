"""参数文件读取、校验与结构摘要。

参数目录约定包含三个文件：
- ``joints.json``: 关节层级（parent 构成树）、力矩/角度上下限、安全阈值、疲劳系数与恢复率
- ``actions.json``: 动作指令序列（引用关节、定点力矩、角度步进、时刻窗口、唯一优先级）
- ``rules.json``:   定点规模、推演时长、互斥规则、按层级的保护策略、疲劳模型

校验产出 :class:`ValidationReport`，包含错误清单（非法参数）与警告；
存在错误时引擎拒绝运行。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from .fp import SCALE, is_fixed_int, load_json

JOINTS_FILE = "joints.json"
ACTIONS_FILE = "actions.json"
RULES_FILE = "rules.json"


@dataclass(frozen=True)
class Joint:
    id: str
    name: str
    parent: str | None
    level: int
    torque_limit_fp: int
    safety_torque_fp: int
    angle_min_fp: int
    angle_max_fp: int
    angle_init_fp: int
    fatigue_coeff_fp: int
    recovery_rate_fp: int


@dataclass(frozen=True)
class Action:
    id: str
    name: str
    joint: str
    torque_fp: int
    torque_sign: int
    angle_delta_fp: int
    start: int
    duration: int
    priority: int
    fatigue_gain_fp: int


@dataclass(frozen=True)
class MutexRule:
    id: str
    name: str
    actions: tuple[str, ...]
    on_conflict: str
    max_defer: int


@dataclass(frozen=True)
class ProtectionPolicy:
    level: int
    code: str
    label: str
    cap_mode: str
    ratio_fp: int
    cooldown_ticks: int


@dataclass
class ValidationReport:
    errors: list[dict[str, str]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def error(self, code: str, target: str, message: str) -> None:
        self.errors.append({"level": "error", "code": code, "target": target, "message": message})

    def warn(self, code: str, target: str, message: str) -> None:
        self.warnings.append({"level": "warning", "code": code, "target": target, "message": message})

    def to_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": self.errors, "warnings": self.warnings}


@dataclass
class Config:
    config_dir: str
    scale: int
    horizon: int
    tick_seconds_fp: int
    max_fatigue_fp: int
    fatigue_critical_share_bp: int
    joints: list[Joint]
    actions: list[Action]
    mutex_rules: list[MutexRule]
    protection: dict[int, ProtectionPolicy]
    report: ValidationReport
    raw: dict[str, Any] = field(default_factory=dict)

    def joint(self, joint_id: str) -> Joint:
        for joint in self.joints:
            if joint.id == joint_id:
                return joint
        raise KeyError(f"未知关节: {joint_id}")

    def action(self, action_id: str) -> Action:
        for action in self.actions:
            if action.id == action_id:
                return action
        raise KeyError(f"未知动作: {action_id}")

    def protection_for_level(self, level: int) -> ProtectionPolicy:
        return self.protection.get(level) or self.protection.get(99) or ProtectionPolicy(
            level=level,
            code="PASSIVE_CLAMP",
            label="默认按力矩上限限矩",
            cap_mode="hard_limit",
            ratio_fp=1000,
            cooldown_ticks=0,
        )


class ConfigValidationError(RuntimeError):
    def __init__(self, report: ValidationReport):
        super().__init__("参数校验失败，共 %d 条非法参数" % len(report.errors))
        self.report = report


def _require_int(doc: dict[str, Any], key: str, target: str, report: ValidationReport,
                  *, positive: bool = False, non_negative: bool = False,
                  default: int | None = None) -> int | None:
    if key not in doc or doc[key] is None:
        if default is not None:
            return default
        report.error("field_missing", target, f"缺少整数字段 `{key}`")
        return None
    value = doc[key]
    if not is_fixed_int(value):
        report.error("field_not_integer", target, f"字段 `{key}` 必须是整数定点值，实际为 {value!r}")
        return None
    if positive and value <= 0:
        report.error("value_not_positive", target, f"字段 `{key}` 必须为正整数定点值，实际为 {value}")
    if non_negative and value < 0:
        report.error("value_negative", target, f"字段 `{key}` 不允许为负，实际为 {value}")
    return value


def _validate_hierarchy(joints_raw: list[dict[str, Any]], report: ValidationReport) -> dict[str, Joint]:
    """校验关节 id 唯一、parent 存在且层级无环，返回 id -> Joint（level 为派生深度）。"""
    by_id: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(joints_raw):
        target = f"joints[{index}]"
        if not isinstance(raw, dict):
            report.error("joint_not_object", target, "关节定义必须是对象")
            continue
        joint_id = raw.get("id")
        if not isinstance(joint_id, str) or not joint_id:
            report.error("joint_id_invalid", target, f"关节缺少非空字符串 id: {raw!r}")
            continue
        if joint_id in by_id:
            report.error("joint_id_duplicate", joint_id, f"关节 id `{joint_id}` 重复定义")
        by_id[joint_id] = raw

    for joint_id, raw in by_id.items():
        target = f"joint:{joint_id}"
        parent = raw.get("parent")
        if parent is not None and not isinstance(parent, str):
            report.error("joint_parent_type", target, f"parent 必须是字符串或 null，实际 {parent!r}")
        elif isinstance(parent, str) and parent not in by_id:
            report.error("joint_parent_missing", target, f"父关节 `{parent}` 不存在于关节层级定义中")

    # 环检测：沿 parent 链做带状态的 DFS（0=未访问 1=在栈中 2=完成）
    state: dict[str, int] = {jid: 0 for jid in by_id}
    cycle_nodes: set[str] = set()

    def visit(node: str, stack: list[str]) -> None:
        state[node] = 1
        parent = by_id[node].get("parent")
        if isinstance(parent, str) and parent in by_id:
            if state[parent] == 1:
                cycle_nodes.update(stack[stack.index(parent):] + [node])
                report.error(
                    "joint_hierarchy_cycle",
                    f"joint:{node}",
                    "关节层级存在环: " + " -> ".join(stack[stack.index(parent):] + [node, parent]),
                )
            elif state[parent] == 0:
                visit(parent, stack + [node])
        state[node] = 2

    for jid in by_id:
        if state[jid] == 0:
            visit(jid, [])

    joints: dict[str, Joint] = {}

    def depth(node: str, seen: set[str]) -> int:
        raw = by_id[node]
        parent = raw.get("parent")
        if not isinstance(parent, str) or parent not in by_id:
            return 0
        if parent in seen or node in cycle_nodes:
            return 0  # 环上节点层级不再参与推演结构
        return 1 + depth(parent, seen | {node})

    for joint_id, raw in by_id.items():
        target = f"joint:{joint_id}"
        name = raw.get("name", joint_id)
        level = depth(joint_id, set())
        torque_limit = _require_int(raw, "torque_limit_fp", target, report, positive=True)
        safety = _require_int(raw, "safety_torque_fp", target, report, positive=True)
        amin = _require_int(raw, "angle_min_fp", target, report)
        amax = _require_int(raw, "angle_max_fp", target, report)
        ainit = _require_int(raw, "angle_init_fp", target, report, default=0)
        coeff = _require_int(raw, "fatigue_coeff_fp", target, report, non_negative=True, default=0)
        recover = _require_int(raw, "recovery_rate_fp", target, report, non_negative=True, default=0)
        if None in (torque_limit, safety, amin, amax, ainit, coeff, recover):
            continue
        if amin >= amax:
            report.error("angle_range_invalid", target, f"角度下限 {amin} 必须小于上限 {amax}")
        if not (amin <= ainit <= amax):
            report.error("angle_init_out_of_range", target,
                         f"初始角度 {ainit} 不在 [{amin}, {amax}] 内")
        if safety > torque_limit:
            report.warn("safety_above_limit", target,
                        f"安全受力阈值 {safety} 高于力矩上限 {torque_limit}，保护阈值设置需复核")
        joints[joint_id] = Joint(
            id=joint_id,
            name=str(name),
            parent=raw.get("parent") if isinstance(raw.get("parent"), str) else None,
            level=level,
            torque_limit_fp=torque_limit,
            safety_torque_fp=safety,
            angle_min_fp=amin,
            angle_max_fp=amax,
            angle_init_fp=ainit,
            fatigue_coeff_fp=coeff,
            recovery_rate_fp=recover,
        )
    return joints


def parse_config(joints_doc: dict[str, Any], actions_doc: dict[str, Any],
                 rules_doc: dict[str, Any], config_dir: str = "") -> Config:
    report = ValidationReport()

    scale = rules_doc.get("fixed_point_scale", SCALE)
    if not is_fixed_int(scale) or scale <= 0:
        report.error("scale_invalid", "rules:fixed_point_scale", f"定点规模必须为正整数，实际 {scale!r}")
        scale = SCALE

    horizon = rules_doc.get("horizon")
    if not is_fixed_int(horizon) or horizon <= 0:
        report.error("horizon_invalid", "rules:horizon", f"推演时刻数必须为正整数，实际 {horizon!r}")
        horizon = 20

    tick_seconds = rules_doc.get("tick_seconds_fp", scale)
    if not is_fixed_int(tick_seconds) or tick_seconds <= 0:
        report.error("tick_seconds_invalid", "rules:tick_seconds_fp", "时刻步长定点值必须为正整数")
        tick_seconds = scale

    fatigue_model = rules_doc.get("fatigue_model", {}) or {}
    max_fatigue = fatigue_model.get("max_fatigue_fp", scale)
    if not is_fixed_int(max_fatigue) or max_fatigue <= 0:
        report.error("fatigue_max_invalid", "rules:fatigue_model.max_fatigue_fp", "疲劳上限必须为正整数定点值")
        max_fatigue = scale
    critical_bp = fatigue_model.get("attribution_fatigue_share_bp", 3000)
    if not is_fixed_int(critical_bp) or not (0 <= critical_bp <= 10000):
        report.error("fatigue_share_invalid", "rules:fatigue_model.attribution_fatigue_share_bp",
                     "疲劳归因占比阈值必须是 [0,10000] 的整数基点")
        critical_bp = 3000

    joints_raw = joints_doc.get("joints")
    if not isinstance(joints_raw, list) or not joints_raw:
        report.error("joints_empty", "joints:joints", "关节定义必须是非空数组")
        joints_map: dict[str, Joint] = {}
    else:
        joints_map = _validate_hierarchy(joints_raw, report)

    actions_raw = actions_doc.get("actions")
    if not isinstance(actions_raw, list) or not actions_raw:
        report.error("actions_empty", "actions:actions", "动作指令序列必须是非空数组")
        actions: list[Action] = []
    else:
        actions = _validate_actions(actions_raw, joints_map, horizon, report)

    mutex_rules = _validate_mutex_rules(rules_doc, actions, report)
    protection = _validate_protection(rules_doc, report)

    config = Config(
        config_dir=config_dir,
        scale=scale,
        horizon=horizon,
        tick_seconds_fp=tick_seconds,
        max_fatigue_fp=max_fatigue,
        fatigue_critical_share_bp=critical_bp,
        joints=list(joints_map.values()),
        actions=actions,
        mutex_rules=mutex_rules,
        protection=protection,
        report=report,
        raw={"joints": joints_doc, "actions": actions_doc, "rules": rules_doc},
    )
    return config


def _validate_actions(actions_raw: list[dict[str, Any]], joints_map: dict[str, Joint],
                     horizon: int, report: ValidationReport) -> list[Action]:
    actions: list[Action] = []
    seen_ids: set[str] = set()
    seen_priorities: dict[int, str] = {}
    for index, raw in enumerate(actions_raw):
        target = f"actions[{index}]"
        if not isinstance(raw, dict):
            report.error("action_not_object", target, "动作指令必须是对象")
            continue
        action_id = raw.get("id")
        if not isinstance(action_id, str) or not action_id:
            report.error("action_id_invalid", target, f"动作缺少非空字符串 id: {raw!r}")
            continue
        if action_id in seen_ids:
            report.error("action_id_duplicate", f"action:{action_id}", "动作 id 重复")
        seen_ids.add(action_id)
        target = f"action:{action_id}"

        joint_id = raw.get("joint")
        if not isinstance(joint_id, str):
            report.error("action_joint_type", target, f"动作引用的关节必须是字符串，实际 {joint_id!r}")
        elif joint_id not in joints_map:
            report.error("action_joint_missing", target, f"动作引用的关节 `{joint_id}` 不存在")

        priority = _require_int(raw, "priority", target, report)
        if priority is not None:
            if priority in seen_priorities:
                report.error("priority_duplicate", target,
                             f"优先级 {priority} 与动作 `{seen_priorities[priority]}` 冲突，优先级必须全局唯一")
            else:
                seen_priorities[priority] = action_id

        torque = _require_int(raw, "torque_fp", target, report, positive=True)
        sign = raw.get("torque_sign", 1)
        if not is_fixed_int(sign) or sign not in (1, -1):
            report.error("torque_sign_invalid", target, f"torque_sign 只能是 1 或 -1，实际 {sign!r}")
            sign = 1
        angle_delta = _require_int(raw, "angle_delta_fp", target, report, default=0)
        start = _require_int(raw, "start", target, report, non_negative=True)
        duration = _require_int(raw, "duration", target, report, positive=True)
        gain = _require_int(raw, "fatigue_gain_fp", target, report, non_negative=True, default=0)

        if start is not None and duration is not None and start + duration > horizon:
            report.error("action_out_of_horizon", target,
                         f"动作窗口 [{start}, {start + duration}) 超出推演时长 [0, {horizon})")
        if None in (priority, torque, angle_delta, start, duration, gain):
            continue
        if isinstance(joint_id, str) and joint_id in joints_map:
            actions.append(Action(
                id=action_id,
                name=str(raw.get("name", action_id)),
                joint=joint_id,
                torque_fp=torque,
                torque_sign=sign,
                angle_delta_fp=angle_delta,
                start=start,
                duration=duration,
                priority=priority,
                fatigue_gain_fp=gain,
            ))
    return actions


def _validate_mutex_rules(rules_doc: dict[str, Any], actions: list[Action],
                          report: ValidationReport) -> list[MutexRule]:
    raw_rules = rules_doc.get("mutex_rules", [])
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, list):
        report.error("mutex_rules_type", "rules:mutex_rules", "互斥规则必须是数组")
        return []
    action_ids = {a.id for a in actions}
    rules: list[MutexRule] = []
    seen_rule_ids: set[str] = set()
    for index, raw in enumerate(raw_rules):
        target = f"mutex_rules[{index}]"
        if not isinstance(raw, dict):
            report.error("mutex_rule_not_object", target, "互斥规则必须是对象")
            continue
        rule_id = raw.get("id")
        if not isinstance(rule_id, str) or not rule_id:
            report.error("mutex_rule_id_invalid", target, "互斥规则缺少 id")
            continue
        if rule_id in seen_rule_ids:
            report.error("mutex_rule_id_duplicate", f"mutex_rule:{rule_id}", "互斥规则 id 重复")
        seen_rule_ids.add(rule_id)
        target = f"mutex_rule:{rule_id}"
        members = raw.get("actions")
        if not isinstance(members, list) or not members:
            report.error("mutex_actions_empty", target, "互斥规则的 actions 必须是非空数组")
            continue
        member_tuple: list[str] = []
        for member in members:
            if not isinstance(member, str):
                report.error("mutex_action_type", target, f"互斥成员必须是动作 id 字符串: {member!r}")
            elif member not in action_ids:
                report.error("mutex_action_missing", target, f"互斥规则引用的动作 `{member}` 不存在")
            else:
                member_tuple.append(member)
        on_conflict = raw.get("on_conflict", "suppress")
        if on_conflict not in ("suppress", "defer"):
            report.error("mutex_policy_invalid", target,
                         f"on_conflict 只能是 suppress 或 defer，实际 {on_conflict!r}")
            on_conflict = "suppress"
        max_defer = raw.get("max_defer", 0)
        if not is_fixed_int(max_defer) or max_defer < 0:
            report.error("mutex_max_defer_invalid", target, f"max_defer 必须是非负整数，实际 {max_defer!r}")
            max_defer = 0
        if on_conflict == "defer" and max_defer <= 0:
            report.warn("mutex_defer_budget_zero", target, "defer 策略但 max_defer=0，冲突动作将直接压制")
        rules.append(MutexRule(
            id=rule_id,
            name=str(raw.get("name", rule_id)),
            actions=tuple(member_tuple),
            on_conflict=on_conflict,
            max_defer=max_defer,
        ))
    return rules


def _validate_protection(rules_doc: dict[str, Any], report: ValidationReport) -> dict[int, ProtectionPolicy]:
    raw_policies = rules_doc.get("protection_policies", {})
    if raw_policies is None:
        return {}
    if not isinstance(raw_policies, dict):
        report.error("protection_type", "rules:protection_policies", "保护策略必须是按层级键的对象")
        return {}
    policies: dict[int, ProtectionPolicy] = {}
    valid_modes = {"zero", "hard_limit", "safety_limit", "ratio"}
    for level_key, raw in raw_policies.items():
        target = f"protection_policies[{level_key}]"
        try:
            level = int(level_key)
        except (TypeError, ValueError):
            report.error("protection_level_invalid", target, f"层级键必须是整数，实际 {level_key!r}")
            continue
        if not isinstance(raw, dict):
            report.error("protection_not_object", target, "保护策略必须是对象")
            continue
        mode = raw.get("cap_mode", "hard_limit")
        if mode not in valid_modes:
            report.error("protection_cap_mode_invalid", target,
                         f"cap_mode 必须是 {sorted(valid_modes)} 之一，实际 {mode!r}")
            mode = "hard_limit"
        ratio = raw.get("ratio_fp", 1000)
        if not is_fixed_int(ratio) or not (0 <= ratio <= 1000):
            report.error("protection_ratio_invalid", target, "ratio_fp 必须是 [0,1000] 的整数定点比例")
            ratio = 1000
        cooldown = raw.get("cooldown_ticks", 0)
        if not is_fixed_int(cooldown) or cooldown < 0:
            report.error("protection_cooldown_invalid", target, "cooldown_ticks 必须是非负整数")
            cooldown = 0
        policies[level] = ProtectionPolicy(
            level=level,
            code=str(raw.get("code", f"PROTECT_L{level}")),
            label=str(raw.get("label", f"层级 {level} 保护")),
            cap_mode=mode,
            ratio_fp=ratio,
            cooldown_ticks=cooldown,
        )
    return policies


def load_config_dir(config_dir: str) -> Config:
    joints_path = os.path.join(config_dir, JOINTS_FILE)
    actions_path = os.path.join(config_dir, ACTIONS_FILE)
    rules_path = os.path.join(config_dir, RULES_FILE)
    for path in (joints_path, actions_path, rules_path):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"缺少参数文件: {path}")
    joints_doc = load_json(joints_path)
    actions_doc = load_json(actions_path)
    rules_doc = load_json(rules_path)
    return parse_config(joints_doc, actions_doc, rules_doc, config_dir=os.path.abspath(config_dir))


def structure_summary(config: Config) -> dict[str, Any]:
    """生成可推演结构摘要（供 `validate` 与记录文件引用）。"""
    tree: dict[str, Any] = {}
    for joint in sorted(config.joints, key=lambda j: (j.level, j.id)):
        tree[joint.id] = {
            "name": joint.name,
            "level": joint.level,
            "parent": joint.parent,
            "torque_limit_nm": joint.torque_limit_fp / config.scale,
            "safety_torque_nm": joint.safety_torque_fp / config.scale,
            "angle_range_deg": [joint.angle_min_fp / config.scale, joint.angle_max_fp / config.scale],
            "angle_init_deg": joint.angle_init_fp / config.scale,
            "fatigue_coeff": joint.fatigue_coeff_fp / config.scale,
            "recovery_rate": joint.recovery_rate_fp / config.scale,
        }
    actions_by_joint: dict[str, list[dict[str, Any]]] = {}
    for action in sorted(config.actions, key=lambda a: a.priority):
        actions_by_joint.setdefault(action.joint, []).append({
            "id": action.id,
            "name": action.name,
            "priority": action.priority,
            "torque_nm": action.torque_fp / config.scale,
            "torque_sign": action.torque_sign,
            "angle_delta_deg": action.angle_delta_fp / config.scale,
            "window_ticks": [action.start, action.start + action.duration],
            "fatigue_gain": action.fatigue_gain_fp / config.scale,
        })
    return {
        "config_dir": config.config_dir,
        "fixed_point_scale": config.scale,
        "horizon_ticks": config.horizon,
        "tick_seconds": config.tick_seconds_fp / config.scale,
        "joint_count": len(config.joints),
        "action_count": len(config.actions),
        "mutex_rule_count": len(config.mutex_rules),
        "joints": tree,
        "actions_by_joint": actions_by_joint,
        "mutex_rules": [
            {"id": r.id, "name": r.name, "actions": list(r.actions),
             "on_conflict": r.on_conflict, "max_defer": r.max_defer}
            for r in config.mutex_rules
        ],
        "protection_policies": {
            str(level): {"code": p.code, "label": p.label, "cap_mode": p.cap_mode,
                         "ratio_fp": p.ratio_fp, "cooldown_ticks": p.cooldown_ticks}
            for level, p in sorted(config.protection.items())
        },
        "fatigue_model": {
            "max_fatigue_fp": config.max_fatigue_fp,
            "attribution_fatigue_share_bp": config.fatigue_critical_share_bp,
        },
        "priority_order": [a.id for a in sorted(config.actions, key=lambda a: a.priority)],
    }
