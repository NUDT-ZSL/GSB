"""Exact deterministic aggregation shared by baseline and shared execution."""

from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


class GroupAccumulator:
    __slots__ = (
        "query_id",
        "station_id",
        "window_id",
        "window_label",
        "water_sum",
        "water_count",
        "alarm_count",
        "telemetry_row_count",
        "opening_count",
    )

    def __init__(self, query_id: str, station_id: str, window_id: str, window_label: str = "") -> None:
        self.query_id = query_id
        self.station_id = station_id
        self.window_id = window_id
        self.window_label = window_label
        self.water_sum = Decimal("0")
        self.water_count = 0
        self.alarm_count = 0
        self.telemetry_row_count = 0
        self.opening_count = 0

    def add_telemetry(self, row: dict[str, str], alarm_codes: list[str]) -> None:
        self.telemetry_row_count += 1
        water = Decimal(str(row["water_level_m"]))
        self.water_sum += water
        self.water_count += 1
        if row.get("alarm_code") in alarm_codes:
            self.alarm_count += 1

    def add_opening(self, row: dict[str, str]) -> None:
        self.opening_count += 1

    def add_from(self, other: "GroupAccumulator") -> None:
        self.water_sum += other.water_sum
        self.water_count += other.water_count
        self.alarm_count += other.alarm_count
        self.telemetry_row_count += other.telemetry_row_count
        self.opening_count += other.opening_count

    def finalize(self) -> dict[str, Any]:
        if self.water_count:
            mean = (self.water_sum / Decimal(self.water_count)).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
            water_mean: float | None = float(mean)
            water_sum_value = float(self.water_sum.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        else:
            water_mean = None
            water_sum_value = 0.0
        return {
            "query_id": self.query_id,
            "station_id": self.station_id,
            "window_id": self.window_id,
            "window_label": self.window_label,
            "water_level_mean": water_mean,
            "water_level_sum": water_sum_value,
            "water_level_count": self.water_count,
            "opening_count": self.opening_count,
            "alarm_count": self.alarm_count,
            "telemetry_row_count": self.telemetry_row_count,
        }


def make_group_key(query_id: str, station_id: str, window_id: str) -> tuple[str, str, str]:
    return query_id, station_id, window_id


def aggregate_routed_items(
    items: list[dict[str, Any]],
    source: str,
    plans_by_id: dict[str, dict[str, Any]],
) -> dict[tuple[str, str, str], GroupAccumulator]:
    """Aggregate routed rows for one source stage."""
    accumulators: dict[tuple[str, str, str], GroupAccumulator] = {}
    for item in items:
        query_id = item["query_id"]
        plan = plans_by_id[query_id]
        window = plan["window"]
        key = make_group_key(query_id, item["station_id"], item["window_id"])
        acc = accumulators.get(key)
        if acc is None:
            acc = GroupAccumulator(query_id, item["station_id"], item["window_id"], window.get("label", ""))
            accumulators[key] = acc
        row = item["row"]
        if source == "telemetry":
            alarm_codes = plan.get("alarm_codes") or ["A01", "A02", "A03"]
            acc.add_telemetry(row, alarm_codes)
        elif source == "opening":
            acc.add_opening(row)
        else:
            raise ValueError(f"unknown source {source}")
    return accumulators


def merge_source_accumulators(
    target: dict[tuple[str, str, str], GroupAccumulator],
    source_accs: dict[tuple[str, str, str], GroupAccumulator],
) -> None:
    for key, acc in source_accs.items():
        existing = target.get(key)
        if existing is None:
            target[key] = acc
        else:
            existing.add_from(acc)


def finalize_query_results(
    plans: list[dict[str, Any]],
    accumulators: dict[tuple[str, str, str], GroupAccumulator],
    trusted_query_ids: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for plan in plans:
        query_id = plan["query_id"]
        if trusted_query_ids is not None and query_id not in trusted_query_ids:
            results[query_id] = {
                "query_id": query_id,
                "status": "untrusted",
                "groups": [],
            }
            continue
        groups = [
            acc.finalize()
            for key, acc in accumulators.items()
            if key[0] == query_id
        ]
        groups.sort(key=lambda group: (group["station_id"], group["window_id"]))
        results[query_id] = {
            "query_id": query_id,
            "status": "trusted",
            "groups": groups,
        }
    return results
