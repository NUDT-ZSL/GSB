from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import AppConfig
from .models import Request


def summarize_category(
    category_name: str,
    requests: list[Request],
    assignments: dict[str, dict[str, Any]],
    config: AppConfig,
) -> dict[str, Any]:
    category = config.categories[category_name]
    waits: list[float] = []
    served_waits: list[float] = []
    unresolved = 0
    for request in requests:
        if request.category != category_name:
            continue
        assignment = assignments.get(request.request_id)
        if assignment is None or assignment.get("assigned_time_minutes") is None:
            unresolved += 1
            waits.append(math.inf)
        else:
            wait = float(assignment["wait_minutes"])
            waits.append(wait)
            served_waits.append(wait)

    if not waits:
        return {
            "requests": 0,
            "served_requests": 0,
            "unresolved_requests": 0,
            "mean_wait_minutes": None,
            "mean_wait_minutes_served": None,
            "max_wait_minutes": None,
            "wait_quantiles_minutes": {"p50": None, "p90": None, "p95": None},
            "sla_wait_minutes": category.sla_wait_minutes,
            "sla_target": category.sla_target,
            "sla_attainment": None,
            "sla_met": None,
            "sla_note": "no peak-window requests",
            "unresolved_waits_are_infinite": False,
        }

    values = np.asarray(waits, dtype=float)
    quantiles = {
        "p50": float(np.quantile(values, 0.5, method=config.quantile_method)),
        "p90": float(np.quantile(values, 0.90, method=config.quantile_method)),
        "p95": float(np.quantile(values, 0.95, method=config.quantile_method)),
    }
    mean_all = float(np.mean(values))
    mean_served = float(np.mean(served_waits)) if served_waits else None
    max_wait = float(np.max(values))
    satisfied = sum(
        1 for value in waits if math.isfinite(value) and value <= category.sla_wait_minutes
    )
    attainment = satisfied / len(waits)
    met = attainment >= category.sla_target - 1e-12
    return {
        "requests": len(waits),
        "served_requests": len(served_waits),
        "unresolved_requests": unresolved,
        "mean_wait_minutes": mean_all,
        "mean_wait_minutes_served": mean_served,
        "max_wait_minutes": max_wait,
        "wait_quantiles_minutes": quantiles,
        "sla_wait_minutes": category.sla_wait_minutes,
        "sla_target": category.sla_target,
        "sla_attainment": attainment,
        "sla_met": met,
        "sla_satisfied_requests": satisfied,
        "sla_note": (
            f"{satisfied}/{len(waits)} peak requests assigned within "
            f"{category.sla_wait_minutes:g} minutes; unresolved requests count as failures"
        ),
        "unresolved_waits_are_infinite": unresolved > 0,
    }


def summarize_categories(
    requests: list[Request],
    assignments: dict[str, dict[str, Any]],
    config: AppConfig,
) -> dict[str, dict[str, Any]]:
    return {
        category_name: summarize_category(
            category_name, requests, assignments, config
        )
        for category_name in config.categories
    }
