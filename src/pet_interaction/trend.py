from __future__ import annotations


def classify_trends(distances: list[float], window: int = 3) -> list[str]:
    """Classify radial distance using the majority vote of recent frame deltas.

    Index 0 has no displacement and is flat, index 1 has one delta and is
    flat under a strict majority. From index 2 onward a three-frame strict
    majority labels the frame as decreasing, increasing or flat.
    """
    if window < 1:
        raise ValueError("trend window must be at least 1")
    trends: list[str] = ["flat"] * len(distances)
    deltas: list[float] = []
    for frame in range(1, len(distances)):
        deltas.append(float(distances[frame] - distances[frame - 1]))
        recent = deltas[-window:]
        positive = sum(1 for delta in recent if delta > 1e-9)
        negative = sum(1 for delta in recent if delta < -1e-9)
        if positive > len(recent) / 2:
            trends[frame] = "increasing"
        elif negative > len(recent) / 2:
            trends[frame] = "decreasing"
    return trends


def trend_turn_frames(trends: list[str], start_frame: int = 0, end_frame: int | None = None) -> list[dict[str, object]]:
    end = len(trends) - 1 if end_frame is None else end_frame
    turns: list[dict[str, object]] = []
    previous = trends[start_frame] if start_frame > 0 else "flat"
    for frame in range(start_frame, end + 1):
        current = trends[frame]
        if current != previous and (
            current in {"decreasing", "increasing"} or previous in {"decreasing", "increasing"}
        ):
            turns.append({"frame": frame, "from": previous, "to": current, "window": 3})
        previous = current
    return turns

