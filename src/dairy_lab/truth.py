"""合成样本真值读取与验收指标核对。"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any


def _read_csv_dicts(path: str | Path) -> list[dict[str, str]]:
    path = Path(path)
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_peak_truth(batch_dir: str | Path) -> list[dict[str, Any]]:
    rows = _read_csv_dicts(Path(batch_dir) / "truth" / "peaks_true.csv")
    peaks: list[dict[str, Any]] = []
    for row in rows:
        def num(key: str) -> float | None:
            value = row.get(key, "")
            return float(value) if value not in ("", None) else None
        peaks.append({
            "batch_id": row.get("batch_id"),
            "channel": row.get("channel"),
            "peak_id": row.get("peak_id"),
            "true_t_s": num("true_t_s"),
            "true_amplitude": num("true_amplitude"),
            "true_sigma_s": num("true_sigma_s"),
            "true_width_baseline_s": num("true_width_baseline_s"),
            "true_resolution_prev": num("true_resolution_prev"),
            "ideal_t_s": num("ideal_t_s"),
            "ideal_height": num("ideal_height"),
            "ideal_width_valley_s": num("ideal_width_valley_s"),
            "ideal_resolution_prev": num("ideal_resolution_prev"),
        })
    return peaks


def load_event_truth(batch_dir: str | Path) -> list[dict[str, Any]]:
    rows = _read_csv_dicts(Path(batch_dir) / "truth" / "events_true.csv")
    events: list[dict[str, Any]] = []
    for row in rows:
        events.append({
            "batch_id": row.get("batch_id"),
            "channel": row.get("channel"),
            "event_id": row.get("event_id"),
            "start_s": float(row["start_s"]),
            "end_s": float(row["end_s"]),
            "duration_s": float(row["duration_s"]),
        })
    return events


def match_detected_to_truth(detected: list[dict[str, Any]],
                            truth: list[dict[str, Any]],
                            tolerance_s: float = 0.6) -> list[dict[str, Any]]:
    """按通道与保留时间把检出峰匹配到真值峰。"""

    matches: list[dict[str, Any]] = []
    used: set[int] = set()
    for true_peak in sorted(truth, key=lambda p: (p["channel"], p["true_t_s"] or 0)):
        candidates = [
            (abs(float(d["time_s"]) - float(true_peak["true_t_s"])), index)
            for index, d in enumerate(detected)
            if index not in used and d.get("channel") == true_peak["channel"]
        ]
        if not candidates:
            matches.append({"truth": true_peak, "detected": None})
            continue
        distance, index = min(candidates, key=lambda item: item[0])
        if distance <= tolerance_s:
            used.add(index)
            matches.append({"truth": true_peak, "detected": detected[index],
                            "position_error_s": distance})
        else:
            matches.append({"truth": true_peak, "detected": None,
                            "nearest_distance_s": distance})
    return matches
