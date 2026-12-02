"""服务端权威模拟引擎：逐帧推进机关与线索状态。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Sequence, Set

from .conditions import eval_expr
from .model import (
    ACTIVE_STATES,
    OP_HOLD,
    OP_RESET,
    OP_TRIGGER,
    BucketedEvent,
    ConditionTable,
    MechState,
)


@dataclass
class SimState:
    mech_states: Dict[int, MechState]
    held_clues: Set[int]

    def clone(self) -> "SimState":
        return SimState(dict(self.mech_states), set(self.held_clues))


@dataclass
class FrameRecord:
    frame: int
    events: List[BucketedEvent]
    mech_states: Dict[int, MechState]
    clue_reachable: Dict[int, bool]
    held_clues: FrozenSet[int]
    eval_traces: Dict[int, dict]  # 本帧求值过条件的机关 -> 求值轨迹树


@dataclass
class Trajectory:
    version: str
    frame_ms: int
    records: List[FrameRecord]

    def record_at(self, frame: int) -> Optional[FrameRecord]:
        for rec in self.records:
            if rec.frame == frame:
                return rec
        return None

    @property
    def frames(self) -> List[int]:
        return [r.frame for r in self.records]


class Engine:
    """每帧先应用输入事件，再按机关编号升序求值条件并推进状态。"""

    def __init__(self, table: ConditionTable, frame_ms: int):
        self.table = table
        self.frame_ms = frame_ms

    def initial_state(self) -> SimState:
        return SimState(
            {mid: MechState.UNTRIGGERED for mid in self.table.mechanisms}, set()
        )

    def run(
        self,
        buffer: Dict[int, List[BucketedEvent]],
        frame_count: int,
        start_frame: int = 0,
        state: Optional[SimState] = None,
        injections: Optional[Dict[int, Dict[int, str]]] = None,
        version: Optional[str] = None,
    ) -> Trajectory:
        sim = state.clone() if state is not None else self.initial_state()
        records: List[FrameRecord] = []
        for frame in range(start_frame, frame_count):
            events = buffer.get(frame, [])
            injection = (injections or {}).get(frame)
            records.append(self.step(sim, frame, events, injection))
        return Trajectory(version or self.table.version, self.frame_ms, records)

    def step(
        self,
        sim: SimState,
        frame: int,
        events: Sequence[BucketedEvent],
        injection: Optional[Dict[int, str]] = None,
    ) -> FrameRecord:
        ops_by_mech: Dict[int, List[str]] = {}
        for be in events:
            ops_by_mech.setdefault(be.event.target, []).append(be.event.op)

        working = dict(sim.mech_states)
        traces: Dict[int, dict] = {}
        for mid in sorted(self.table.mechanisms):
            mech = self.table.mechanisms[mid]
            cur = working[mid]
            ops = ops_by_mech.get(mid, [])
            new = cur
            if OP_RESET in ops:
                new = MechState.RESET
            elif OP_TRIGGER in ops:
                if cur in (MechState.UNTRIGGERED, MechState.RESET):
                    res, trace = eval_expr(mech.condition, working, sim.held_clues)
                    traces[mid] = trace
                    if res:
                        new = MechState.TRIGGERED
                elif cur == MechState.TRIGGERED:
                    new = MechState.HELD
            elif OP_HOLD in ops:
                if cur == MechState.TRIGGERED:
                    new = MechState.HELD
            else:
                if cur == MechState.TRIGGERED:
                    res, trace = eval_expr(mech.condition, working, sim.held_clues)
                    traces[mid] = trace
                    new = MechState.HELD if res else MechState.RESET
                elif cur == MechState.HELD and mech.auto_reset:
                    res, trace = eval_expr(mech.condition, working, sim.held_clues)
                    traces[mid] = trace
                    if not res:
                        new = MechState.RESET
            working[mid] = new

        held = set(sim.held_clues)
        reachable: Dict[int, bool] = {}
        for cid in sorted(self.table.clues):
            clue = self.table.clues[cid]
            ok = all(working[m] in ACTIVE_STATES for m in clue.requires_mechs) and all(
                c in held for c in clue.requires_clues
            )
            if cid in held:
                ok = True
            reachable[cid] = ok
            if ok:
                held.add(cid)

        sim.mech_states = working
        sim.held_clues = held

        if injection:
            for mid, state_name in injection.items():
                working[int(mid)] = MechState(state_name)

        return FrameRecord(
            frame=frame,
            events=list(events),
            mech_states=dict(working),
            clue_reachable=reachable,
            held_clues=frozenset(held),
            eval_traces=traces,
        )
