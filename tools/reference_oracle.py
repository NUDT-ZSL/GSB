#!/usr/bin/env python3
"""Independent whole-batch reference implementation for pollinator-ledger-v1.

The estimator is deliberately written from the protocol rather than from the
C++ source: each cohort is normalised by its total observation duration, then
the group ratio is evaluated on summed normalised counts and durations.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

SCALE = 1000.0
Z95 = 1.959963984540054
POISSON_ZERO_UPPER = 3.0
POISSON_ONE_LOWER = 0.0253473186774682
POISSON_ONE_UPPER = 5.571643390938891


@dataclass
class Record:
    period: int
    plot: int
    group: int
    duration: int
    count: int
    interrupted: bool


@dataclass
class Ledger:
    path: str
    schema: str = "pollinator-ledger-v1"
    seed: int = 0
    periods: list[int] = field(default_factory=list)
    plots: list[int] = field(default_factory=list)
    groups: list[int] = field(default_factory=list)
records: list[Record] = field(default_factory=list)


def parse_ledger(path: Path) -> Ledger:
    ledger = Ledger(path=str(path))
    records: list[Record] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("@"):
                meta = dict(token.split("=", 1) for token in line.split()[1:] if "=" in token)
                if line.split(None, 1)[0] == "@meta":
                    ledger.schema = meta.get("schema", ledger.schema)
                    ledger.seed = int(meta.get("seed", "0"))
                continue
            fields = line.split()
            if len(fields) != 6:
                raise ValueError(f"line {line_number}: expected six fields, got {len(fields)}")
            period, plot, group, duration, count, flag = (int(value) for value in fields)
            if flag not in (0, 1):
                raise ValueError(f"line {line_number}: interrupted flag must be 0 or 1")
            if duration <= 0 or count < 0:
                raise ValueError(f"line {line_number}: invalid duration or count")
            records.append(Record(period, plot, group, duration, count, bool(flag)))
    ledger.periods = sorted({record.period for record in records})
    ledger.plots = sorted({record.plot for record in records})
    ledger.groups = sorted({record.group for record in records})
    ledger.records = records
    return ledger


def build_windows(periods: list[int], mode: str = "native", cohort: int = 1) -> list[list[int]]:
    if mode == "native":
        return [[period] for period in periods]
    if mode == "mixed":
        pattern = [1, 2, 3, 2]
        windows: list[list[int]] = []
        cursor = 0
        index = 0
        while cursor < len(periods):
            span = pattern[index % len(pattern)]
            windows.append(periods[cursor : cursor + span])
            cursor += span
            index += 1
        return windows
    return [periods[cursor : cursor + cohort] for cursor in range(0, len(periods), cohort)]


def poisson_interval(rate: float, count: int, duration: int) -> tuple[float, float]:
    if duration <= 0:
        return 0.0, 0.0
    if count == 0:
        return 0.0, POISSON_ZERO_UPPER * SCALE / duration
    if count == 1:
        return POISSON_ONE_LOWER * SCALE / duration, POISSON_ONE_UPPER * SCALE / duration
    return -1.0, -1.0


def aggregate(
    ledger: Ledger,
    windows: list[list[int]],
    include_interrupted: bool = False,
) -> dict:
    group_ids = ledger.groups
    records = ledger.records
    sums: dict[tuple[int, int], tuple[float, float]] = {}
    total_duration: dict[int, float] = {}
    raw_composition: dict[int, dict] = {
        group: {
            "records": 0,
            "positive_records": 0,
            "zero_records": 0,
            "duration": 0,
            "count": 0,
            "max_record_count": 0,
            "periods": set(),
            "plots": set(),
        }
        for group in group_ids
    }
    included = 0
    excluded = 0
    period_to_window: dict[int, int] = {}
    for window_id, window_periods in enumerate(windows):
        total_duration[window_id] = 0.0
        for period in window_periods:
            period_to_window[period] = window_id

    for record in records:
        if record.interrupted and not include_interrupted:
            excluded += 1
            continue
        window_id = period_to_window.get(record.period)
        if window_id is None:
            continue
        key = (window_id, record.group)
        old_count, old_duration = sums.get(key, (0.0, 0.0))
        sums[key] = (old_count + record.count, old_duration + record.duration)
        total_duration[window_id] += record.duration
        composition = raw_composition[record.group]
        composition["records"] += 1
        if record.count > 0:
            composition["positive_records"] += 1
        else:
            composition["zero_records"] += 1
        composition["duration"] += record.duration
        composition["count"] += record.count
        composition["max_record_count"] = max(
            composition["max_record_count"], record.count
        )
        composition["periods"].add(record.period)
        composition["plots"].add(record.plot)
        included += 1

    numerator = {group: 0.0 for group in group_ids}
    denominator = {group: 0.0 for group in group_ids}
    for (window_id, group), (count, duration) in sums.items():
        total = total_duration[window_id]
        if total <= 0:
            continue
        numerator[group] += count / total
        denominator[group] += duration / total

    rates = {
        group: (SCALE * numerator[group] / denominator[group] if denominator[group] > 0 else 0.0)
        for group in group_ids
    }

    influence_sum = {group: 0.0 for group in group_ids}
    influence_sq = {group: 0.0 for group in group_ids}
    influence_n = {group: 0 for group in group_ids}
    for window_id, window_periods in enumerate(windows):
        total = total_duration[window_id]
        if total <= 0:
            continue
        for group in group_ids:
            count, duration = sums.get((window_id, group), (0.0, 0.0))
            a = count / total
            b = duration / total
            if denominator[group] > 0:
                influence = (
                    SCALE
                    * (a * denominator[group] - numerator[group] * b)
                    / (denominator[group] * denominator[group])
                )
            else:
                influence = 0.0
            influence_sum[group] += influence
            influence_sq[group] += influence * influence
            influence_n[group] += 1

    groups = {}
    for group in group_ids:
        composition = raw_composition[group]
        raw_count = composition["count"]
        raw_duration = composition["duration"]
        n = influence_n[group]
        variance = 0.0
        if n > 1:
            mean = influence_sum[group] / n
            cluster_variance = n / (n - 1) * max(
                0.0, influence_sq[group] - n * mean * mean
            )
            variance = max(variance, cluster_variance)
        if raw_duration > 0:
            variance = max(
                variance,
                SCALE
                * SCALE
                * raw_count
                / (raw_duration * raw_duration),
            )
        lo, hi = poisson_interval(rates[group], raw_count, raw_duration)
        if lo < 0 and rates[group] > 0:
            safe_variance = max(0.0, variance)
            se = math.sqrt(safe_variance) / rates[group]
            exponent = min(50.0, Z95 * max(0.0, se))
            lo = rates[group] * math.exp(-exponent)
            hi = rates[group] * math.exp(exponent)
        if not math.isfinite(lo):
            lo = 0.0
        if not math.isfinite(hi):
            hi = 0.0
        groups[group] = {
            "group_id": group,
            "richness": rates[group],
            "richness_ci": {"lo": lo, "hi": hi, "width": hi - lo, "finite": True},
            "effective_records": composition["records"],
            "positive_records": composition["positive_records"],
            "zero_records": composition["zero_records"],
            "effective_duration_sec": raw_duration,
            "effective_periods": len(composition["periods"]),
            "occupied_plots": len(composition["plots"]),
            "plot_ids": sorted(composition["plots"]),
            "total_count": raw_count,
            "max_record_count": composition["max_record_count"],
            "zero_count": raw_count == 0,
            "singleton_count": raw_count == 1,
            "single_plot": len(composition["plots"]) == 1,
        }

    mean_richness = (
        sum(groups[group]["richness"] for group in group_ids) / len(group_ids)
        if group_ids
        else 0.0
    )
    for group in group_ids:
        entry = groups[group]
        if mean_richness > 0:
            entry["evenness"] = entry["richness"] / mean_richness
            entry["evenness_ci"] = {
                "lo": entry["richness_ci"]["lo"] / mean_richness,
                "hi": entry["richness_ci"]["hi"] / mean_richness,
                "width": entry["richness_ci"]["width"] / mean_richness,
                "finite": True,
            }
        else:
            entry["evenness"] = 0.0
            entry["evenness_ci"] = {"lo": 0.0, "hi": 0.0, "width": 0.0, "finite": True}

    order = sorted(group_ids, key=lambda group: (-groups[group]["richness"], group))
    return {
        "groups": groups,
        "order": order,
        "mean_richness": mean_richness,
        "window_count": len(windows),
        "included_records": included,
        "excluded_interrupted_records": excluded,
        "estimator": "period_normalized_ratio",
    }


def class_summary(reference: dict, name: str, predicate, conclusion: str) -> dict | None:
    ids = [
        group
        for group in sorted(reference["groups"])
        if predicate(reference["groups"][group])
    ]
    if not ids:
        return None
    return {
        "name": name,
        "group_ids": ids,
        "group_count": len(ids),
        "effective_records": sum(
            reference["groups"][group]["effective_records"] for group in ids
        ),
        "effective_duration_sec": sum(
            reference["groups"][group]["effective_duration_sec"] for group in ids
        ),
        "total_count": sum(reference["groups"][group]["total_count"] for group in ids),
        "conclusion": conclusion,
    }


def build_reference(ledger: Ledger, include_interrupted: bool = False) -> dict:
    windows = build_windows(ledger.periods)
    result = aggregate(ledger, windows, include_interrupted=include_interrupted)
    groups = result["groups"]
    for group_id, entry in groups.items():
        entry["reference_richness"] = entry["richness"]
        entry["reference_evenness"] = entry["evenness"]
        entry["reference_width_richness"] = entry["richness_ci"]["width"]
        entry["reference_width_evenness"] = entry["evenness_ci"]["width"]
        if entry["zero_count"]:
            entry["boundary_class"] = "zero_count"
        elif entry["singleton_count"]:
            entry["boundary_class"] = "singleton_count"
        elif entry["single_plot"]:
            entry["boundary_class"] = "single_plot"
        else:
            entry["boundary_class"] = "ordinary"

    interrupted_cells = []
    interrupted_periods = []
    for record in ledger.records:
        if record.interrupted:
            interrupted_cells.append(
                {
                    "period": record.period,
                    "plot": record.plot,
                    "group": record.group,
                    "duration_sec": record.duration,
                    "count": record.count,
                }
            )
    interrupted_periods = sorted({cell["period"] for cell in interrupted_cells})

    classes = [
        summary
        for summary in [
            class_summary(
                result,
                "zero_count",
                lambda entry: entry["zero_count"],
                "zero-count groups retained; no adjacent-group merge",
            ),
            class_summary(
                result,
                "singleton_count",
                lambda entry: entry["singleton_count"],
                "single-visit groups retained; exact Poisson interval",
            ),
            class_summary(
                result,
                "single_plot",
                lambda entry: entry["single_plot"],
                "single-plot groups retained; coverage composition reported",
            ),
        ]
        if summary is not None
    ]
    if interrupted_cells:
        affected_groups = sorted({cell["group"] for cell in interrupted_cells})
        classes.append(
            {
                "name": "interrupted_cells",
                "group_ids": affected_groups,
                "group_count": len(affected_groups),
                "effective_records": len(interrupted_cells),
                "effective_duration_sec": sum(cell["duration_sec"] for cell in interrupted_cells),
                "total_count": sum(cell["count"] for cell in interrupted_cells),
                "conclusion": "interrupted cells removed with period/plot/group traceability",
            }
        )

    return {
        "schema": "pollinator-reference-v1",
        "ledger_path": ledger.path,
        "seed": ledger.seed,
        "periods": len(ledger.periods),
        "plots": len(ledger.plots),
        "groups": len(ledger.groups),
        "records": len(ledger.records),
        "interrupted_records": len(interrupted_cells),
        "interrupted_periods": interrupted_periods,
        "reference_definition": (
            "whole-batch period-normalized ratio after removal of interrupted cells"
        ),
        "mean_richness": result["mean_richness"],
        "order": result["order"],
        "group_entries": groups,
        "classes": classes,
    }


def _reject_nonfinite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _reject_nonfinite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_reject_nonfinite(item) for item in value]
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    reference = build_reference(parse_ledger(args.ledger))
    with_interrupted = build_reference(parse_ledger(args.ledger), include_interrupted=True)
    for group_id, entry in reference["group_entries"].items():
        entry["with_interrupted_richness"] = with_interrupted["group_entries"][group_id][
            "richness"
        ]
        entry["with_interrupted_evenness"] = with_interrupted["group_entries"][group_id][
            "evenness"
        ]
        entry["deviation_with_interrupted_reference"] = (
            abs(entry["with_interrupted_richness"] - entry["richness"])
            / max(abs(entry["richness"]), 1e-9)
        )
    reference["with_interrupted"] = with_interrupted
    args.out.write_text(
        json.dumps(_reject_nonfinite(reference), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote reference for {reference['periods']} periods and {reference['groups']} groups")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
