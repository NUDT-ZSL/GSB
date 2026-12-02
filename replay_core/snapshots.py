"""状态快照：按固定间隔写入，支持恢复后续推进与版本识别。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .engine import SimState, Trajectory
from .model import MechState


@dataclass
class Snapshot:
    version: str          # 生成该快照的条件表版本
    fingerprint: str      # 条件表内容指纹，区分同版本号下的内容变化
    frame: int
    mech_states: Dict[int, str]
    clue_reachable: Dict[int, bool]
    held_clues: List[int]
    pending_events: List[dict]  # 当前帧内累积的待处理输入事件

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "fingerprint": self.fingerprint,
            "frame": self.frame,
            "mech_states": {str(k): v for k, v in self.mech_states.items()},
            "clue_reachable": {str(k): v for k, v in self.clue_reachable.items()},
            "held_clues": list(self.held_clues),
            "pending_events": list(self.pending_events),
        }

    @staticmethod
    def from_dict(data: dict) -> "Snapshot":
        return Snapshot(
            version=data["version"],
            fingerprint=data["fingerprint"],
            frame=int(data["frame"]),
            mech_states={int(k): v for k, v in data["mech_states"].items()},
            clue_reachable={int(k): bool(v) for k, v in data["clue_reachable"].items()},
            held_clues=[int(c) for c in data["held_clues"]],
            pending_events=list(data["pending_events"]),
        )


def take_snapshots(
    trajectory: Trajectory, table, interval: int
) -> List[Snapshot]:
    """在轨迹覆盖的帧区间内按固定间隔写快照。"""
    if interval <= 0:
        raise ValueError("interval 必须为正整数")
    snaps: List[Snapshot] = []
    for rec in trajectory.records:
        if rec.frame % interval != 0:
            continue
        snaps.append(
            Snapshot(
                version=table.version,
                fingerprint=table.fingerprint(),
                frame=rec.frame,
                mech_states={mid: st.value for mid, st in rec.mech_states.items()},
                clue_reachable=dict(rec.clue_reachable),
                held_clues=sorted(rec.held_clues),
                pending_events=[
                    {
                        "seq": be.event.seq,
                        "timestamp": be.event.timestamp,
                        "op": be.event.op,
                        "target": be.event.target,
                        "anomaly": be.anomaly,
                    }
                    for be in rec.events
                ],
            )
        )
    return snaps


def state_from_snapshot(
    snap: Snapshot,
    expected_version: Optional[str] = None,
    expected_fingerprint: Optional[str] = None,
) -> SimState:
    """从快照恢复模拟状态；版本 / 指纹不匹配时抛出 ValueError 以识别版本变化。"""
    if expected_version is not None and snap.version != expected_version:
        raise ValueError(
            "快照版本不匹配: 快照=%s, 期望=%s" % (snap.version, expected_version)
        )
    if expected_fingerprint is not None and snap.fingerprint != expected_fingerprint:
        raise ValueError(
            "快照指纹不匹配: 快照=%s, 期望=%s"
            % (snap.fingerprint, expected_fingerprint)
        )
    return SimState(
        {mid: MechState(name) for mid, name in snap.mech_states.items()},
        set(snap.held_clues),
    )


def nearest_snapshot_before(
    snapshots: List[Snapshot], frame: int, strict: bool = True
) -> Optional[Snapshot]:
    """返回指定帧之前（默认严格小于）最近的一个快照。"""
    best = None
    for snap in snapshots:
        if snap.frame < frame or (not strict and snap.frame == frame):
            if best is None or snap.frame > best.frame:
                best = snap
    return best
