"""逐帧事件检测：记录员间碰撞与脱队。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .forces import formation_radius
from .scene import Scene


@dataclass
class Event:
    event_id: int
    frame: int
    time: float
    kind: str  # collision | break_formation
    agent_ids: list[str]
    positions: list[list[float]]
    metric: float
    threshold: float
    reason: str

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "frame": self.frame,
            "time": self.time,
            "kind": self.kind,
            "agent_ids": list(self.agent_ids),
            "positions": [list(p) for p in self.positions],
            "metric": float(self.metric),
            "threshold": float(self.threshold),
            "reason": self.reason,
        }


@dataclass
class EventDetector:
    scene: Scene
    next_id: int = 1
    previous_breaks: set[str] = field(default_factory=set)

    def detect(
        self,
        frame: int,
        positions: dict[str, np.ndarray],
        radii: dict[str, float],
        center: np.ndarray,
    ) -> list[Event]:
        events: list[Event] = []
        ids = sorted(positions)

        for index, left_id in enumerate(ids):
            for right_id in ids[index + 1 :]:
                distance = float(np.linalg.norm(positions[left_id] - positions[right_id]))
                safe = radii[left_id] + radii[right_id]
                if distance < safe:
                    events.append(
                        Event(
                            event_id=-1,
                            frame=frame,
                            time=frame * self.scene.dt,
                            kind="collision",
                            agent_ids=[left_id, right_id],
                            positions=[
                                positions[left_id].tolist(),
                                positions[right_id].tolist(),
                            ],
                            metric=distance,
                            threshold=safe,
                            reason=(
                                f"两两距离 {distance:.4f} 小于避让半径之和 "
                                f"{radii[left_id]:.3f}+{radii[right_id]:.3f}={safe:.4f}"
                            ),
                        )
                    )

        expected_radius = formation_radius(self.scene)
        # 行进中队伍实际平均半径可能大于几何槽位半径；取两者较大值为基准，
        # 容忍倍数内的稳定行进不算脱队，仅捕获真正掉队的离群成员。
        mean_radius = float(
            np.mean([np.linalg.norm(positions[rid] - center) for rid in ids])
        )
        reference_radius = max(expected_radius, mean_radius)
        break_threshold = reference_radius * self.scene.formation.break_tolerance
        current_breaks: set[str] = set()
        for rid in ids:
            center_distance = float(np.linalg.norm(positions[rid] - center))
            if center_distance > break_threshold:
                current_breaks.add(rid)
                events.append(
                    Event(
                        event_id=-1,
                        frame=frame,
                        time=frame * self.scene.dt,
                        kind="break_formation",
                        agent_ids=[rid],
                        positions=[positions[rid].tolist()],
                        metric=center_distance,
                        threshold=break_threshold,
                        reason=(
                            f"距队伍中心 {center_distance:.4f} 超出队形参考半径 "
                            f"{reference_radius:.3f}（几何半径 {expected_radius:.3f}）的容忍倍数 "
                            f"{self.scene.formation.break_tolerance:.2f}，阈值 {break_threshold:.4f}"
                        ),
                    )
                )
        self.previous_breaks = current_breaks

        # 同一帧内先按首个记录员标识、再按次标识、最后按类型排序。
        events.sort(key=lambda item: (item.agent_ids[0], item.agent_ids[1:], item.kind))
        for event in events:
            event.event_id = self.next_id
            self.next_id += 1
        return events
