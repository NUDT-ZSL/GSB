"""Normalise raw observations and align them with the caliber version table.

Rules (kept explicit so reviewers can audit every replaced/imputed value):

* Duplicate ``(station, direction, month)`` rows keep the record with the
  largest ``load_order`` (latest feed).  The replaced row is logged.
* Every series is expanded onto a continuous monthly grid; missing months are
  linearly interpolated between known neighbours and flagged
  ``imputed = 1``.  Leading/trailing gaps use the nearest known value.
* Each month is attributed to the caliber version effective at that month.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .monthutil import month_range, parse_month


@dataclass
class NormalizedSeries:
    station: str
    direction: str
    months: list[int]
    values: np.ndarray
    imputed: np.ndarray  # bool array
    caliber_versions: list[str]
    caliber_at_month: dict[int, str]
    missing_count: int
    imputed_months: list[int]


@dataclass
class IngestionReport:
    series: dict[tuple[str, str], NormalizedSeries] = field(default_factory=dict)
    duplicates: list[dict] = field(default_factory=list)
    missing_stats: list[dict] = field(default_factory=list)


def load_observations(rows) -> list[dict]:
    cleaned = []
    for row in rows:
        cleaned.append({
            "station": str(row["station"]),
            "direction": str(row["direction"]),
            "month": parse_month(row["month"]),
            "value": float(row["value"]),
            "load_order": int(row.get("load_order", 1)),
        })
    return cleaned


def load_caliber(rows) -> dict[str, list[tuple[int, str, float]]]:
    table: dict[str, list[tuple[int, str, float]]] = {}
    for row in rows:
        table.setdefault(str(row["station"]), []).append((
            parse_month(row["effective_month"]),
            str(row["version"]),
            float(row.get("inflow_shift", 0.0)),
        ))
    for station in table:
        table[station].sort(key=lambda item: item[0])
    return table


def normalize(observations, caliber_table,
              start_month: int, end_month: int) -> IngestionReport:
    rows = load_observations(observations)
    months = month_range(start_month, end_month)

    # Deduplicate: latest load_order wins, ties keep the larger value.
    chosen: dict[tuple, dict] = {}
    report = IngestionReport()
    for row in rows:
        key = (row["station"], row["direction"], row["month"])
        incumbent = chosen.get(key)
        if incumbent is None:
            chosen[key] = row
            continue
        winner, loser = _pick(incumbent, row)
        chosen[key] = winner
        report.duplicates.append({
            "station": key[0],
            "direction": key[1],
            "month": key[2],
            "kept_value": winner["value"],
            "kept_load_order": winner["load_order"],
            "dropped_value": loser["value"],
            "dropped_load_order": loser["load_order"],
            "rule": "max load_order; tie -> larger value",
        })

    keys = sorted({(r["station"], r["direction"]) for r in chosen.values()})
    for station, direction in keys:
        by_month = {m: chosen[(station, direction, m)]["value"]
                    for m in months
                    if (station, direction, m) in chosen}
        values = np.array([by_month.get(m, np.nan) for m in months],
                          dtype=float)
        imputed = np.isnan(values)
        filled = _interpolate(values.copy())
        caliber_at = _attribute_caliber(station, months, caliber_table)
        norm = NormalizedSeries(
            station=station,
            direction=direction,
            months=list(months),
            values=filled,
            imputed=imputed,
            caliber_versions=[caliber_at[m] for m in months],
            caliber_at_month=caliber_at,
            missing_count=int(imputed.sum()),
            imputed_months=[m for m, flag in zip(months, imputed) if flag],
        )
        report.series[(station, direction)] = norm
        report.missing_stats.append({
            "station": station,
            "direction": direction,
            "months_total": len(months),
            "missing_count": norm.missing_count,
            "imputed_months": list(norm.imputed_months),
        })
    return report


def _pick(left: dict, right: dict) -> tuple[dict, dict]:
    if (right["load_order"], right["value"]) > (left["load_order"],
                                                 left["value"]):
        return right, left
    return left, right


def _interpolate(values: np.ndarray) -> np.ndarray:
    n = len(values)
    known = np.flatnonzero(~np.isnan(values))
    if known.size == 0:
        raise ValueError("cannot interpolate a series with no observations")
    all_idx = np.arange(n)
    values = np.interp(all_idx, known, values[known])
    return values


def _attribute_caliber(station, months, caliber_table):
    schedule = caliber_table.get(station, [])
    result = {}
    for month in months:
        version = None
        for effective, ver, _shift in schedule:
            if effective <= month:
                version = ver
            else:
                break
        result[month] = version if version is not None else "unversioned"
    return result
