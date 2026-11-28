from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .gaze import unit
from .loader import LoadedProject


@dataclass(frozen=True, slots=True)
class GestureState:
    event_id: str
    prop_id: str
    intensity: float
    direction: np.ndarray


def choose_gesture(project: LoadedProject, frame: int) -> GestureState | None:
    active = [
        event
        for event in project.events
        if event["kind"] == "gesture" and int(event["start_frame"]) <= frame <= int(event["end_frame"])
    ]
    if not active:
        return None
    # Deterministic arbitration in dense event windows: intensity, then
    # earlier onset, then event id.
    event = sorted(
        active,
        key=lambda item: (-float(item["intensity"]), int(item["start_frame"]), str(item["id"])),
    )[0]
    prop_id = str(event["prop_id"])
    if "direction" in event:
        direction = unit(np.asarray(event["direction"], dtype=np.float64))
    else:
        hand = project.keypoints["owner"][frame]["right_hand"]
        target = project.props[prop_id].center
        direction = unit(target - hand)
    return GestureState(
        event_id=str(event["id"]),
        prop_id=prop_id,
        intensity=float(event["intensity"]),
        direction=direction,
    )

