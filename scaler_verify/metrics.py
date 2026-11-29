"""Metric series loading, per-service aggregation, missing-probe inheritance.

Input JSON layout:
{
  "tick_seconds": 30,
  "series": [
    {"tick": 0, "service": "catalog-query", "metric": "store_order_rps",
     "value": 123.0},
    {"tick": 4, "service": "store-order", "metric": "inventory_deduction_rps",
     "value": null, "missing": true},
  ]
}

Points sharing (service, metric, tick) are averaged into one snapshot.
A point with "missing": true (or null value) is a probe-missing marker:
the tick inherits the previous valid value and the inheritance chain is
recorded. Missing values are never silently filled with zero. If the very
first tick of a service is missing, a structured error is raised because
there is nothing to inherit from.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Tuple

from .errors import DeclarationError, FieldError, E_BAD_METRIC_SERIES
from .model import FilledMetric


def load_series(path: str) -> Tuple[int, List[Dict[str, Any]]]:
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    tick_seconds = int(doc.get("tick_seconds", 30))
    series = doc.get("series")
    if not isinstance(series, list):
        raise DeclarationError([FieldError(
            code=E_BAD_METRIC_SERIES, file=os.path.basename(path),
            field_path="series",
            message="metric file must contain a 'series' list")])
    return tick_seconds, series


def aggregate(series: List[Dict[str, Any]], metric_names: set
              ) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """Aggregate raw points into {service: {tick: {metric, value, missing}}}.

    Only metrics referenced by normalized policies are kept. Multiple
    samples of the same (service, metric, tick) are averaged; a missing
    marker dominates samples for its (service, metric, tick).
    """
    errors: List[FieldError] = []
    buckets: Dict[Tuple[str, str, int], Dict[str, Any]] = {}
    for idx, point in enumerate(series):
        path = f"series[{idx}]"
        try:
            service = point["service"]
            metric = point["metric"]
            tick = int(point["tick"])
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(FieldError(
                code=E_BAD_METRIC_SERIES, file="metrics", field_path=path,
                message=f"malformed metric point: {exc}",
                raw_value=point))
            continue
        if metric not in metric_names:
            continue
        key = (service, metric, tick)
        missing = bool(point.get("missing")) or point.get("value") is None
        slot = buckets.setdefault(key, {"values": [], "missing": False})
        if missing:
            slot["missing"] = True
        else:
            slot["values"].append(float(point["value"]))
    if errors:
        raise DeclarationError(errors)

    out: Dict[str, Dict[int, Dict[str, Any]]] = {}
    for (service, metric, tick), slot in buckets.items():
        if slot["missing"] and not slot["values"]:
            value, is_missing = None, True
        else:
            value = sum(slot["values"]) / len(slot["values"])
            is_missing = False
        out.setdefault(service, {})[tick] = {
            "metric": metric, "value": value, "missing": is_missing,
        }
    return out


def fill_missing(service: str, snapshots: Dict[int, Dict[str, Any]],
                 ticks: List[int]) -> List[FilledMetric]:
    """Fill probe-missing ticks by inheriting the previous valid value."""
    filled: List[FilledMetric] = []
    last_value = None
    last_tick = None
    chain: List[int] = []
    for tick in ticks:
        snap = snapshots.get(tick)
        if snap is not None and not snap["missing"]:
            last_value = snap["value"]
            last_tick = tick
            chain = [tick]
            filled.append(FilledMetric(tick=tick, value=last_value,
                                       inherited=False, inherited_from=None,
                                       chain=list(chain)))
        else:
            if last_value is None:
                raise DeclarationError([FieldError(
                    code=E_BAD_METRIC_SERIES, file="metrics",
                    field_path=f"{service}.tick[{tick}]",
                    message="probe-missing at first tick; no previous valid "
                            "value to inherit",
                    raw_value=snap)])
            chain.append(tick)
            filled.append(FilledMetric(tick=tick, value=last_value,
                                       inherited=True,
                                       inherited_from=last_tick,
                                       chain=list(chain)))
    return filled


def prepare_metrics(metrics_path: str, metric_names: set,
                    services: List[str]
                    ) -> Tuple[int, Dict[str, List[FilledMetric]]]:
    """Load, aggregate and fill metrics for every declared service."""
    tick_seconds, series = load_series(metrics_path)
    aggregated = aggregate(series, metric_names)
    all_ticks = sorted({t for svc in aggregated.values() for t in svc})
    if not all_ticks:
        raise DeclarationError([FieldError(
            code=E_BAD_METRIC_SERIES, file=os.path.basename(metrics_path),
            field_path="series",
            message="no metric points match declared services")])
    ticks = list(range(all_ticks[0], all_ticks[-1] + 1))
    filled: Dict[str, List[FilledMetric]] = {}
    for service in services:
        filled[service] = fill_missing(service, aggregated.get(service, {}),
                                       ticks)
    return tick_seconds, filled
