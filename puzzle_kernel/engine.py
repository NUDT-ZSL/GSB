"""确定性事件推演内核。

语义约定（与验收口径一致）：
- 逻辑时刻 = 事件步 t（1..N）内的有序迁移时刻；步首为初始快照 S0（全 untriggered）。
- 每个事件步依次执行：事件效果（场景/事件线索来源）-> 结算相位
  （上一步 fired 的机关 triggered -> held，记 hold）-> 级联相位
  （按机关编号升序扫描，重复扫描至不动点；同一扫描内先处理触发后处理复位）。
- 同一时刻多个机关同时满足触发条件时，严格按机关编号升序依次迁移；
  低编号机关在同一步内的迁移会立即被高编号机关的条件求值看到。
- 机关状态四态：untriggered / triggered（本步刚触发）/ held（已触发且保持）/ reset（一次性复位后）。
- 线索持有为单调闭包：source 模式要求来源事件/授随机已发生且全部前置线索已持有；
  prereq 模式线索（聚合线索）在全部前置满足时即解锁。
"""
from __future__ import annotations

from typing import Any

from .conditions import EvalContext, eval_condition
from .model import Project


UNTRIGGERED = "untriggered"
TRIGGERED = "triggered"
HELD = "held"
RESET = "reset"

STATE_LABELS = {
    UNTRIGGERED: "未触发",
    TRIGGERED: "已触发",
    HELD: "保持",
    RESET: "已复位",
}

PRODUCTIVE_ACTIONS = {"fire", "reset"}


class SimResult:
    def __init__(self, project: Project):
        self.project = project
        self.events = project.events
        self.mech_order = sorted(project.mech_map)
        self.clue_order = sorted(project.clue_map)
        self.migrations: list[dict[str, Any]] = []
        self.clue_acquisitions: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, str]] = []
        self.state_table: dict[str, list[str]] = {m: [UNTRIGGERED] for m in self.mech_order}
        self.mech_outcomes: dict[str, dict[str, Any]] = {
            m: {
                "fire_step": None, "fire_tick": None, "fire_seq": None,
                "reset_step": None, "reset_tick": None, "reset_seq": None,
                "hold_steps": [], "final_state": UNTRIGGERED,
            }
            for m in self.mech_order
        }
        self.clue_first_acq: dict[str, dict[str, Any]] = {}
        self.halt: dict[str, Any] = {}
        self.scoped: bool = False

    def clue_held_final(self, clue_id: str) -> bool:
        return clue_id in self.clue_first_acq

    def to_record(self) -> dict[str, Any]:
        return {
            "steps_count": len(self.events),
            "mech_order": self.mech_order,
            "state_labels": STATE_LABELS,
            "state_table": self.state_table,
            "snapshots": self.snapshots,
            "migrations": self.migrations,
            "clue_acquisitions": self.clue_acquisitions,
            "step_tables": self.steps,
            "mech_outcomes": self.mech_outcomes,
            "clue_first_acq": self.clue_first_acq,
            "halt": self.halt,
            "scoped": self.scoped,
        }


def _clue_sources(project: Project) -> dict[str, list[tuple[str, str]]]:
    sources: dict[str, list[tuple[str, str]]] = {cid: [] for cid in project.clue_map}
    for event in project.events:
        clue = event.get("clue")
        if clue in sources:
            sources[clue].append(("event", event["id"]))
    for mech in project.mechanisms:
        for clue in mech.get("grants", []) or []:
            if clue in sources:
                sources[clue].append(("mech", mech["id"]))
    return sources


def run_simulation(
    project: Project,
    scope_mechs: set[str] | None = None,
    scope_clues: set[str] | None = None,
    reuse: dict[str, Any] | None = None,
) -> SimResult:
    """执行确定性推演。

    scope_mechs/scope_clues 非空时为局部重推：范围内节点正常迁移，
    范围外机关状态从 reuse（基线记录的 state_table）镜像读取，
    范围外线索持有时刻从 reuse.clue_acq_by_clue 读取。
    """
    sim = SimResult(project)
    sim.scoped = scope_mechs is not None
    active_mechs = set(scope_mechs) if scope_mechs is not None else set(sim.mech_order)
    active_clues = set(scope_clues) if scope_clues is not None else set(sim.clue_order)
    base_table: dict[str, list[str]] = (reuse or {}).get("state_table", {})
    base_acq: dict[str, dict[str, Any]] = (reuse or {}).get("clue_acq_by_clue", {})

    clue_sources = _clue_sources(project)
    states: dict[str, str] = {m: UNTRIGGERED for m in sim.mech_order}
    held: set[str] = set()
    source_occurred: set[tuple[str, str]] = set()

    tick = 0
    cur_step = 0
    step_seq = 0

    def next_tick() -> int:
        nonlocal tick
        tick += 1
        return tick

    def record_acquisition(clue_id: str, step: int, source: tuple[str, str] | None) -> dict[str, Any]:
        rec = {
            "clue": clue_id,
            "step": step,
            "tick": next_tick(),
            "source_kind": source[0] if source else "prereq_closure",
            "source_id": source[1] if source else None,
            "prerequisites": list(project.clue_map.get(clue_id, {}).get("prerequisites", []) or []),
        }
        sim.clue_acquisitions.append(rec)
        sim.clue_first_acq[clue_id] = rec
        return rec

    for clue_id in sorted(project.initial_clues):
        if clue_id in project.clue_map and clue_id not in held:
            held.add(clue_id)
            record_acquisition(clue_id, 0, ("initial", "initial"))

    sim.snapshots.append(dict(states))

    def clue_is_held(clue_id: str) -> bool:
        if clue_id in held:
            return True
        if reuse is not None and clue_id not in active_clues:
            acq = base_acq.get(clue_id)
            if acq is None:
                return False
            return int(acq.get("step", 0)) <= cur_step
        return False

    def update_clue_closure(step: int) -> list[dict[str, Any]]:
        gained: list[dict[str, Any]] = []
        changed = True
        while changed:
            changed = False
            for clue_id in sim.clue_order:
                if clue_id in held:
                    continue
                if clue_id not in active_clues:
                    continue
                clue_def = project.clue_map.get(clue_id, {})
                prereqs = clue_def.get("prerequisites", []) or []
                if not all(clue_is_held(p) for p in prereqs):
                    continue
                mode = clue_def.get("unlock_mode", "source")
                chosen_source: tuple[str, str] | None = None
                if mode == "source":
                    candidates = [s for s in clue_sources.get(clue_id, []) if s in source_occurred]
                    if not candidates:
                        continue
                    chosen_source = sorted(candidates)[0]
                held.add(clue_id)
                gained.append(record_acquisition(clue_id, step, chosen_source))
                changed = True
        return gained

    def state_of(mech_id: str) -> str:
        if mech_id in states:
            return states[mech_id]
        return UNTRIGGERED

    for event in project.events:
        cur_step = int(event["step"])
        step_seq = 0
        event_tick = next_tick()
        etype = event.get("type")
        if etype == "move":
            scene = event.get("to_scene") or event.get("scene")
        else:
            scene = event.get("scene")

        step_migrations: list[dict[str, Any]] = []
        step_acquired: list[dict[str, Any]] = []

        def log_migration(mech_id: str, frm: str, to: str, action: str, rule: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal step_seq
            step_seq += 1
            rec = {
                "seq": step_seq,
                "tick": next_tick(),
                "step": cur_step,
                "mech": mech_id,
                "from_state": frm,
                "to_state": to,
                "action": action,
                "rule": rule,
                "detail": detail or {},
            }
            sim.migrations.append(rec)
            step_migrations.append(rec)
            outcome = sim.mech_outcomes[mech_id]
            if action == "fire":
                outcome["fire_step"] = cur_step
                outcome["fire_tick"] = rec["tick"]
                outcome["fire_seq"] = rec["seq"]
            elif action == "reset":
                outcome["reset_step"] = cur_step
                outcome["reset_tick"] = rec["tick"]
                outcome["reset_seq"] = rec["seq"]
            elif action == "hold":
                outcome["hold_steps"].append(cur_step)
            return rec

        # 事件直接提供的线索来源（拾取/查看）
        event_clue = event.get("clue")
        if event_clue:
            source_occurred.add(("event", event["id"]))

        # 局部重推时，为范围外机关镜像步首状态（含上一步 triggered->held 的结算）
        if reuse is not None:
            for mech_id in sim.mech_order:
                if mech_id in active_mechs:
                    continue
                row = base_table.get(mech_id)
                prev = row[cur_step - 1] if row and cur_step - 1 < len(row) else UNTRIGGERED
                states[mech_id] = HELD if prev == TRIGGERED else prev

        ctx = EvalContext(cur_step, event, scene, state_of, clue_is_held)

        # 结算相位：triggered -> held
        for mech_id in sim.mech_order:
            if states[mech_id] == TRIGGERED:
                if mech_id in active_mechs:
                    log_migration(mech_id, TRIGGERED, HELD, "hold", "settle")
                states[mech_id] = HELD

        step_acquired.extend(update_clue_closure(cur_step))

        # 级联相位：升序扫描 + 不动点
        guard_passes = 0
        while True:
            changed = False
            guard_passes += 1
            if guard_passes > len(sim.mech_order) + 2:
                break
            for mech_id in sim.mech_order:
                if mech_id not in active_mechs:
                    continue
                mech_def = project.mech_map[mech_id]
                current = states[mech_id]
                if current == UNTRIGGERED:
                    if eval_condition(mech_def.get("trigger"), ctx):
                        log_migration(mech_id, UNTRIGGERED, TRIGGERED, "fire", "trigger",
                                      {"trigger": mech_def.get("trigger")})
                        states[mech_id] = TRIGGERED
                        for clue_id in mech_def.get("grants", []) or []:
                            source_occurred.add(("mech", mech_id))
                        step_acquired.extend(update_clue_closure(cur_step))
                        changed = True
                elif current in (TRIGGERED, HELD):
                    reset_def = mech_def.get("reset")
                    if isinstance(reset_def, dict) and reset_def.get("when") is not None:
                        if eval_condition(reset_def["when"], ctx):
                            log_migration(mech_id, current, RESET, "reset", "reset",
                                          {"once": bool(reset_def.get("once", True)), "when": reset_def["when"]})
                            states[mech_id] = RESET
                            changed = True
            if not changed:
                break

        for mech_id in sim.mech_order:
            sim.state_table[mech_id].append(states[mech_id])
            sim.mech_outcomes[mech_id]["final_state"] = states[mech_id]
        sim.snapshots.append(dict(states))
        sim.steps.append({
            "step": cur_step,
            "event": event,
            "event_id": event.get("id"),
            "event_type": etype,
            "scene": scene,
            "event_tick": event_tick,
            "migrations": list(step_migrations),
            "snapshot": dict(states),
            "clues_held": sorted(held),
            "clue_acquired": list(step_acquired),
        })

    productive = [m for m in sim.migrations if m["action"] in PRODUCTIVE_ACTIONS]
    last_productive_step = max((m["step"] for m in productive), default=0)
    final_snapshot = sim.snapshots[-1] if sim.snapshots else {}
    halt_snapshot = sim.snapshots[last_productive_step] if last_productive_step < len(sim.snapshots) else final_snapshot
    sim.halt = {
        "halt_step": last_productive_step,
        "last_productive_step": last_productive_step,
        "total_steps": len(project.events),
        "productive_migration_count": len(productive),
        "stable_untriggered": sorted(m for m in sim.mech_order if final_snapshot.get(m) == UNTRIGGERED),
        "stable_reset": sorted(m for m in sim.mech_order if final_snapshot.get(m) == RESET),
        "stable_held": sorted(m for m in sim.mech_order if final_snapshot.get(m) == HELD),
        "stable_triggered": sorted(m for m in sim.mech_order if final_snapshot.get(m) == TRIGGERED),
        "halt_snapshot_step": last_productive_step,
        "halt_snapshot": dict(halt_snapshot),
        "tail_empty_steps": len(project.events) - last_productive_step,
        "verdict": "stable_halt",
    }
    return sim


def state_at_tick(sim: SimResult, tick: int) -> dict[str, str]:
    """重建某个全局 tick 时刻的机关状态（应用 tick <= 给定值的迁移）。"""
    states = {m: UNTRIGGERED for m in sim.mech_order}
    for mig in sim.migrations:
        if mig["tick"] <= tick:
            states[mig["mech"]] = mig["to_state"]
        else:
            break
    return states


def clues_at_tick(sim: SimResult, tick: int) -> set[str]:
    return {rec["clue"] for rec in sim.clue_acquisitions if rec["tick"] <= tick}
