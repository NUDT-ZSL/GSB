from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .features import FrameFeatures
from .utils import median_filter_1d


@dataclass
class CategoryLadder:
    codes: list[str]
    names: list[str]
    upper_bounds_hz: list[float]
    internal_bounds_hz: list[float]

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "CategoryLadder":
        ladder = config["category_ladder"]
        codes = [str(item["code"]) for item in ladder]
        names = [str(item.get("name", code)) for item, code in zip(ladder, codes)]
        upper = [float(item["centroid_max_hz"]) for item in ladder]
        if len(codes) < 2:
            raise ValueError("category_ladder must contain at least two steps")
        if any(upper[i] >= upper[i + 1] for i in range(len(upper) - 1)):
            raise ValueError("category_ladder centroid_max_hz must be strictly increasing")
        return cls(codes=codes, names=names, upper_bounds_hz=upper, internal_bounds_hz=upper[:-1])

    def raw_index(self, centroid: float | np.ndarray) -> np.ndarray:
        return np.digitize(np.asarray(centroid, dtype=float), self.internal_bounds_hz, right=False)

    def code(self, index: int | np.ndarray) -> str | list[str]:
        if isinstance(index, np.ndarray):
            return [self.codes[int(value)] for value in index]
        return self.codes[int(index)]

    def name(self, index: int) -> str:
        return self.names[int(index)]


@dataclass
class SwitchCandidate:
    station_id: str
    switch_index: int
    frame_index: int
    time_s: float
    from_category: str
    to_category: str
    from_index: int
    to_index: int
    centroid_before_hz: float
    centroid_after_hz: float
    confidence: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "switch_index": self.switch_index,
            "frame_index": self.frame_index,
            "time_s": round(self.time_s, 6),
            "from_category": self.from_category,
            "to_category": self.to_category,
            "from_index": self.from_index,
            "to_index": self.to_index,
            "centroid_before_hz": round(self.centroid_before_hz, 3),
            "centroid_after_hz": round(self.centroid_after_hz, 3),
            "confidence": round(self.confidence, 4),
        }


def stabilize_category_sequence(
    centroid_hz: np.ndarray,
    ladder: CategoryLadder,
    config: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return raw indices, smoothed centroid and hysteresis/debounced stable indices."""
    cls_cfg = config.get("classification", {})
    median_window = int(cls_cfg.get("median_filter_frames", 3))
    margin = float(cls_cfg.get("hysteresis_margin_hz", 55.0))
    min_hold = int(cls_cfg.get("min_hold_frames", 3))

    smoothed = median_filter_1d(centroid_hz, median_window)
    raw = ladder.raw_index(smoothed)
    n_levels = len(ladder.codes)
    stable = np.zeros(len(smoothed), dtype=int)
    current = int(raw[0])
    candidate = current
    hold = 0

    for index, value in enumerate(smoothed):
        proposed = int(raw[index])
        if proposed != current:
            allowed = True
            if proposed > current and proposed == current + 1 and current < n_levels - 1:
                boundary = ladder.internal_bounds_hz[current]
                if value < boundary + margin:
                    allowed = False
            elif proposed < current and proposed == current - 1 and current > 0:
                boundary = ladder.internal_bounds_hz[current - 1]
                if value > boundary - margin:
                    allowed = False
            if not allowed:
                proposed = current

        if proposed != current:
            if proposed == candidate:
                hold += 1
            else:
                candidate = proposed
                hold = 1
            if hold >= min_hold:
                current = proposed
                candidate = current
                hold = 0
        else:
            candidate = current
            hold = 0
        stable[index] = current

    return raw.astype(int), stable.astype(int), smoothed


def extract_switch_candidates(
    features: FrameFeatures,
    stable_indices: np.ndarray,
    ladder: CategoryLadder,
) -> list[SwitchCandidate]:
    switches: list[SwitchCandidate] = []
    switch_number = 0
    for frame_index in range(1, len(stable_indices)):
        before = int(stable_indices[frame_index - 1])
        after = int(stable_indices[frame_index])
        if before == after:
            continue
        time_before = float(features.times_s[frame_index - 1])
        time_after = float(features.times_s[frame_index])
        switch_time = 0.5 * (time_before + time_after)
        centroid_before = float(features.centroid_hz[frame_index - 1])
        centroid_after = float(features.centroid_hz[frame_index])
        boundary_index = min(before, after)
        if boundary_index < len(ladder.internal_bounds_hz):
            boundary = ladder.internal_bounds_hz[boundary_index]
            boundary_distance = min(abs(centroid_before - boundary), abs(centroid_after - boundary))
        else:
            boundary_distance = 1000.0
        confidence = float(
            np.clip(0.65 + 0.35 * np.tanh(max(0.0, 250.0 - boundary_distance) / 250.0), 0.5, 1.0)
        )
        switches.append(
            SwitchCandidate(
                station_id=features.station_id,
                switch_index=switch_number,
                frame_index=frame_index,
                time_s=switch_time,
                from_category=ladder.code(before),
                to_category=ladder.code(after),
                from_index=before,
                to_index=after,
                centroid_before_hz=centroid_before,
                centroid_after_hz=centroid_after,
                confidence=confidence,
            )
        )
        switch_number += 1
    return switches
