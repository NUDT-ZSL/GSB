"""条件表局部修订后的受影响帧段计算与局部重演。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .conditions import expr_refs
from .divergence import DivergenceReport, compare_trajectories
from .engine import Engine, Trajectory
from .model import BucketedEvent, ConditionTable, MechState
from .snapshots import Snapshot, nearest_snapshot_before, state_from_snapshot


def dependency_closure(
    table: ConditionTable, revised_mech_ids: Sequence[int]
) -> Tuple[Set[int], Set[int]]:
    """沿条件引用与线索依赖反向闭包：受修订机关影响的机关与线索集合。"""
    affected_mechs: Set[int] = set(int(m) for m in revised_mech_ids)
    affected_clues: Set[int] = set()
    changed = True
    while changed:
        changed = False
        for mid, mech in table.mechanisms.items():
            if mid in affected_mechs:
                continue
            ref_mechs, ref_clues = expr_refs(mech.condition)
            if (ref_mechs & affected_mechs) or (ref_clues & affected_clues):
                affected_mechs.add(mid)
                changed = True
        for cid, clue in table.clues.items():
            if cid in affected_clues:
                continue
            if (set(clue.requires_mechs) & affected_mechs) or (
                set(clue.requires_clues) & affected_clues
            ):
                affected_clues.add(cid)
                changed = True
    return affected_mechs, affected_clues


def affected_start_frame(
    baseline: Trajectory,
    buffer: Dict[int, List[BucketedEvent]],
    affected_mechs: Set[int],
    affected_clues: Set[int],
) -> int:
    """受影响帧区间起点：受影响机关首次收到输入或偏离初始状态、
    或受影响线索首次进入持有集合的最早帧。"""
    for rec in baseline.records:
        if any(
            rec.mech_states.get(m, MechState.UNTRIGGERED) != MechState.UNTRIGGERED
            for m in affected_mechs
        ):
            return rec.frame
        if any(c in rec.held_clues for c in affected_clues):
            return rec.frame
        if any(be.event.target in affected_mechs for be in rec.events):
            return rec.frame
    for frame in sorted(buffer):
        if any(be.event.target in affected_mechs for be in buffer[frame]):
            return frame
    return 0


@dataclass
class PartialReplayResult:
    affected_mechs: List[int]
    affected_clues: List[int]
    affected_start: int
    restored_from_frame: Optional[int]  # None 表示从初始状态起步
    snapshot_version_transition: Optional[dict]
    trajectory: Trajectory
    consistent_with_full: bool
    first_diff_frame: Optional[int]

    def to_dict(self) -> dict:
        return {
            "affected_mechs": self.affected_mechs,
            "affected_clues": self.affected_clues,
            "affected_start": self.affected_start,
            "restored_from_frame": self.restored_from_frame,
            "snapshot_version_transition": self.snapshot_version_transition,
            "consistent_with_full": self.consistent_with_full,
            "first_diff_frame": self.first_diff_frame,
        }


def partial_replay(
    new_table: ConditionTable,
    frame_ms: int,
    frame_count: int,
    buffer: Dict[int, List[BucketedEvent]],
    baseline: Trajectory,
    snapshots: Sequence[Snapshot],
    revised_mech_ids: Sequence[int],
    full_replay: Trajectory,
) -> PartialReplayResult:
    """仅重演受影响帧段，并与全量重演结果逐帧对照。"""
    mechs, clues = dependency_closure(new_table, revised_mech_ids)
    start = affected_start_frame(baseline, buffer, mechs, clues)

    snap = nearest_snapshot_before(list(snapshots), start, strict=True)
    engine = Engine(new_table, frame_ms)
    transition = None
    if snap is not None:
        state = state_from_snapshot(snap)  # 故意跨版本恢复，记录版本迁移
        start_frame = snap.frame + 1
        restored_from = snap.frame
        if snap.version != new_table.version:
            transition = {"from": snap.version, "to": new_table.version}
    else:
        state = engine.initial_state()
        start_frame = 0
        restored_from = None

    segment = engine.run(
        buffer,
        frame_count,
        start_frame=start_frame,
        state=state,
        version=new_table.version,
    )
    report = compare_trajectories(full_replay, segment)
    return PartialReplayResult(
        affected_mechs=sorted(mechs),
        affected_clues=sorted(clues),
        affected_start=start,
        restored_from_frame=restored_from,
        snapshot_version_transition=transition,
        trajectory=segment,
        consistent_with_full=report is None,
        first_diff_frame=report.frame if report else None,
    )
