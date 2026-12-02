"""逐帧逐字段比对基准轨迹与重演轨迹，定位首次分歧帧。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .engine import Trajectory
from .model import MechState
from .snapshots import Snapshot


@dataclass
class FieldDiff:
    field: str
    baseline: str
    replay: str

    def to_dict(self) -> dict:
        return {"field": self.field, "baseline": self.baseline, "replay": self.replay}


@dataclass
class DivergenceReport:
    frame: int
    diffs: List[FieldDiff]
    nearest_snapshot_frame: Optional[int]

    def to_dict(self) -> dict:
        return {
            "frame": self.frame,
            "nearest_snapshot_frame": self.nearest_snapshot_frame,
            "diffs": [d.to_dict() for d in self.diffs],
        }


def _state_name(value) -> str:
    if isinstance(value, MechState):
        return value.value
    return str(value)


def compare_frame_records(base_rec, replay_rec) -> List[FieldDiff]:
    """对同一帧的机关状态、线索可达标记、玩家持线集合逐字段比较。"""
    diffs: List[FieldDiff] = []
    mech_ids = sorted(set(base_rec.mech_states) | set(replay_rec.mech_states))
    for mid in mech_ids:
        b = _state_name(base_rec.mech_states.get(mid, "<absent>"))
        r = _state_name(replay_rec.mech_states.get(mid, "<absent>"))
        if b != r:
            diffs.append(FieldDiff("mech[%d]" % mid, b, r))
    clue_ids = sorted(set(base_rec.clue_reachable) | set(replay_rec.clue_reachable))
    for cid in clue_ids:
        b = base_rec.clue_reachable.get(cid)
        r = replay_rec.clue_reachable.get(cid)
        if b != r:
            diffs.append(FieldDiff("clue[%d]" % cid, str(b), str(r)))
    b_held = sorted(base_rec.held_clues)
    r_held = sorted(replay_rec.held_clues)
    if b_held != r_held:
        diffs.append(FieldDiff("held_clues", str(b_held), str(r_held)))
    return diffs


def compare_trajectories(
    baseline: Trajectory,
    replay: Trajectory,
    snapshots: Sequence[Snapshot] = (),
) -> Optional[DivergenceReport]:
    """返回首次分歧报告；两条轨迹在公共帧区间完全一致时返回 None。"""
    base_by_frame = {r.frame: r for r in baseline.records}
    replay_by_frame = {r.frame: r for r in replay.records}
    common = sorted(set(base_by_frame) & set(replay_by_frame))
    for frame in common:
        diffs = compare_frame_records(base_by_frame[frame], replay_by_frame[frame])
        if diffs:
            snap_frames = [s.frame for s in snapshots if s.frame < frame]
            nearest = max(snap_frames) if snap_frames else None
            return DivergenceReport(frame=frame, diffs=diffs, nearest_snapshot_frame=nearest)
    return None
