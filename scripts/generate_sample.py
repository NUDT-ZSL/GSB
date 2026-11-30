from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
SEED = 20261115
DATE = "2026-11-15"
TZ = ZoneInfo("Asia/Shanghai")

CATEGORIES = {
    "delivery": {
        "skill": "delivery",
        "mean_service_minutes": 9.0,
        "hourly_rates": {
            8: 10.0, 9: 10.0, 10: 10.0, 11: 10.0,
            12: 18.0, 13: 18.0, 14: 18.0, 15: 18.0,
            16: 26.0, 17: 26.0, 18: 26.0, 19: 26.0,
            20: 12.0, 21: 12.0,
        },
    },
    "cleaning": {
        "skill": "cleaning",
        "mean_service_minutes": 28.0,
        "hourly_rates": {
            8: 4.0, 9: 4.0, 10: 4.0, 11: 4.0,
            12: 8.0, 13: 8.0, 14: 8.0, 15: 8.0,
            16: 12.0, 17: 12.0, 18: 12.0, 19: 12.0,
            20: 6.0, 21: 6.0,
        },
    },
    "maintenance": {
        "skill": "maintenance",
        "mean_service_minutes": 42.0,
        "hourly_rates": {
            8: 2.0, 9: 2.0, 10: 2.0, 11: 2.0,
            12: 3.0, 13: 3.0, 14: 3.0, 15: 3.0,
            16: 5.0, 17: 5.0, 18: 5.0, 19: 5.0,
            20: 3.0, 21: 3.0,
        },
    },
}


def generate_nhpp(
    *,
    category: str,
    spec: dict,
    start: datetime,
    end: datetime,
) -> list[dict]:
    rng = random.Random(f"{SEED}:{category}")
    max_rate = max(spec["hourly_rates"].values())
    events: list[dict] = []
    elapsed = 0.0
    horizon = (end - start).total_seconds() / 3600.0
    while True:
        elapsed += rng.expovariate(max_rate)
        if elapsed >= horizon:
            break
        event_time = start + timedelta(hours=elapsed)
        hour = event_time.hour
        local_rate = spec["hourly_rates"][hour]
        if rng.random() <= local_rate / max_rate:
            events.append(
                {
                    "category": category,
                    "arrival_time": event_time.isoformat(timespec="seconds"),
                    "service_minutes": round(
                        rng.expovariate(1.0 / spec["mean_service_minutes"]), 3
                    ),
                    "required_skill": spec["skill"],
                }
            )
    return events


def main() -> None:
    start = datetime(2026, 11, 15, 8, 0, tzinfo=TZ)
    end = datetime(2026, 11, 15, 22, 0, tzinfo=TZ)
    rows: list[dict] = []
    for category, spec in CATEGORIES.items():
        rows.extend(
            generate_nhpp(
                category=category,
                spec=spec,
                start=start,
                end=end,
            )
        )
    rows.sort(key=lambda row: (row["arrival_time"], row["category"]))
    for index, row in enumerate(rows, start=1):
        row["request_id"] = f"REQ-{index:06d}"
    output = ROOT / "samples" / "requests.jsonl"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(rows)} requests to {output}")
    for category in CATEGORIES:
        peak = [
            row
            for row in rows
            if row["category"] == category
            and "16:00:00" <= row["arrival_time"][11:19] < "20:00:00"
        ]
        print(f"{category}: total={sum(row['category'] == category for row in rows)}, peak={len(peak)}")


if __name__ == "__main__":
    main()
