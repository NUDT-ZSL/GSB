"""巢口影像巡检时刻表加载与时间对齐。"""
from __future__ import annotations

from pathlib import Path

from .io_utils import read_csv, read_json


def load_schedule(input_dir: str | Path) -> list[dict]:
    """优先读 JSON（含原始条目），回退 CSV。返回按时间排序的巡检条目。"""
    input_dir = Path(input_dir)
    json_path = input_dir / "schedule" / "inspection_schedule.json"
    if json_path.exists():
        data = read_json(json_path)
        entries = data["entries"]
    else:
        rows = read_csv(input_dir / "schedule" / "inspection_schedule.csv")
        entries = [{"inspection_id": r["inspection_id"],
                    "time_sec": float(r["time_sec"]),
                    "location": r["location"], "check_item": r["check_item"],
                    "note": r.get("note", "")} for r in rows]
    return sorted(entries, key=lambda e: float(e["time_sec"]))


def entries_in_range(start_sample: int, end_sample: int, sample_rate: int,
                     schedule: list[dict]) -> list[dict]:
    """返回巡检时刻落在 [start_sample, end_sample) 内的条目（跨越覆盖）。"""
    t0 = start_sample / sample_rate
    t1 = end_sample / sample_rate
    return [e for e in schedule if t0 <= float(e["time_sec"]) < t1]


def inspection_ids(start_sample: int, end_sample: int, sample_rate: int,
                   schedule: list[dict]) -> tuple[str, str]:
    entries = entries_in_range(start_sample, end_sample, sample_rate, schedule)
    ids = ";".join(e["inspection_id"] for e in entries)
    times = ";".join(f"{float(e['time_sec']):.2f}s" for e in entries)
    return ids, times
