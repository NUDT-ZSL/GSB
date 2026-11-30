from __future__ import annotations

import math
from datetime import timedelta
from typing import Any

import numpy as np

from .config import AppConfig
from .models import Request
from .timeutil import isoformat_in_zone


def ks_exponential_test(samples: list[float]) -> dict[str, Any]:
    """Approximate one-sample KS test against Exp(rate=1/mean)."""
    n = len(samples)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "statistic": None,
            "p_value": None,
            "passed": False,
            "note": "no observations",
        }
    values = np.asarray(samples, dtype=float)
    if np.any(values < 0):
        return {
            "n": n,
            "mean": float(np.mean(values)),
            "statistic": None,
            "p_value": None,
            "passed": False,
            "note": "negative observations are incompatible with an exponential distribution",
        }
    mean = float(np.mean(values))
    if mean <= 0:
        return {
            "n": n,
            "mean": mean,
            "statistic": None,
            "p_value": None,
            "passed": False,
            "note": "non-positive mean",
        }
    ordered = np.sort(values)
    cdf = 1.0 - np.exp(-ordered / mean)
    upper = np.arange(1, n + 1, dtype=float) / n
    lower = np.arange(0, n, dtype=float) / n
    statistic = float(np.max(np.maximum(np.abs(cdf - upper), np.abs(cdf - lower)))
    )
    scale = math.sqrt(n)
    lam = (scale + 0.12 + 0.11 / scale) * statistic
    if lam <= 0:
        p_value = 1.0
    else:
        total = 0.0
        for k in range(1, 101):
            term = math.exp(-2.0 * k * k * lam * lam)
            total += term if k % 2 == 1 else -term
        p_value = min(1.0, max(0.0, 2.0 * total))
    return {
        "n": n,
        "mean": mean,
        "statistic": statistic,
        "p_value": p_value,
        "passed": p_value >= 0.05,
        "note": (
            "KS against an exponential fitted from the same sample; "
            "the p-value is asymptotic and does not fully account for parameter estimation"
        ),
    }


def _service_summary(request_rows: list[Request], quantile_method: str) -> dict[str, Any]:
    durations = [request.service_minutes for request in request_rows]
    if not durations:
        return {
            "n": 0,
            "mean_minutes": None,
            "std_minutes": None,
            "coefficient_of_variation": None,
            "quantiles_minutes": {},
            "ks_exponential": ks_exponential_test([]),
        }
    values = np.asarray(durations, dtype=float)
    quantiles = {}
    for probability in (0.5, 0.75, 0.9, 0.95, 0.99):
        quantiles[f"p{int(probability * 100)}"] = float(
            np.quantile(values, probability, method=quantile_method)
        )
    mean = float(np.mean(values))
    std = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
    return {
        "n": len(values),
        "mean_minutes": mean,
        "std_minutes": std,
        "coefficient_of_variation": (std / mean if mean > 0 else None),
        "quantiles_minutes": quantiles,
        "ks_exponential": ks_exponential_test(durations),
    }


def _hourly_counts(
    request_rows: list[Request], config: AppConfig
) -> list[dict[str, Any]]:
    start = config.analysis_origin_minutes
    end = config.analysis_end_minutes
    result: list[dict[str, Any]] = []
    cursor = start
    while cursor < end - 1e-9:
        right = min(cursor + 60.0, end)
        count = sum(1 for request in request_rows if cursor <= request.arrival_minutes < right)
        actual_start = config.simulation_start + timedelta(minutes=cursor)
        actual_end = config.simulation_start + timedelta(minutes=right)
        hours = (right - cursor) / 60.0
        result.append(
            {
                "bucket_start": isoformat_in_zone(actual_start, config.timezone),
                "bucket_end": isoformat_in_zone(actual_end, config.timezone),
                "arrivals": count,
                "exposure_hours": hours,
                "arrival_rate_per_hour": (count / hours if hours > 0 else None),
            }
        )
        cursor = right
    return result


def estimate_demand(
    requests: list[Request],
    config: AppConfig,
) -> dict[str, Any]:
    analysis_requests = [
        request
        for request in requests
        if config.analysis_origin_minutes
        <= request.arrival_minutes
        < config.analysis_end_minutes
    ]
    categories: dict[str, dict[str, Any]] = {}
    for category_name, category in config.categories.items():
        rows = [
            request
            for request in analysis_requests
            if request.category == category_name
        ]
        rows.sort(key=lambda request: (request.arrival_minutes, request.request_id))
        intervals = [
            rows[index].arrival_minutes - rows[index - 1].arrival_minutes
            for index in range(1, len(rows))
        ]
        arrival_rate = len(rows) / config.analysis_hours if config.analysis_hours > 0 else None
        interarrival_ks = ks_exponential_test(intervals)
        interarrival_ks["passed"] = bool(
            interarrival_ks.get("p_value") is not None
            and interarrival_ks["p_value"] >= config.exponentiality_alpha
            and interarrival_ks["n"] >= config.min_test_samples
        )
        service = _service_summary(rows, config.quantile_method)
        service_ks = service["ks_exponential"]
        service_ks["passed"] = bool(
            service_ks.get("p_value") is not None
            and service_ks["p_value"] >= config.exponentiality_alpha
            and service_ks["n"] >= config.min_test_samples
        )

        if interarrival_ks["n"] < config.min_test_samples:
            arrival_reason = (
                f"insufficient interarrival observations "
                f"({interarrival_ks['n']} < {config.min_test_samples})"
            )
        elif not interarrival_ks["passed"]:
            arrival_reason = (
                f"KS p={interarrival_ks['p_value']:.4g} < alpha="
                f"{config.exponentiality_alpha:g}"
            )
        else:
            arrival_reason = (
                f"KS p={interarrival_ks['p_value']:.4g} >= alpha="
                f"{config.exponentiality_alpha:g}"
            )

        if service_ks["n"] < config.min_test_samples:
            service_reason = (
                f"insufficient service observations "
                f"({service_ks['n']} < {config.min_test_samples})"
            )
        elif not service_ks["passed"]:
            service_reason = (
                f"KS p={service_ks['p_value']:.4g} < alpha="
                f"{config.exponentiality_alpha:g}"
            )
        else:
            service_reason = (
                f"KS p={service_ks['p_value']:.4g} >= alpha="
                f"{config.exponentiality_alpha:g}"
            )

        analytic_eligible = bool(
            interarrival_ks["passed"] and service_ks["passed"]
        )
        if analytic_eligible:
            rationale = (
                "Both fitted interarrival and service-duration KS tests pass; "
                "Erlang C is permitted as a bounded cross-check, subject to its "
                "single-class/shared-seat assumptions."
            )
        else:
            rationale = (
                "At least one exponentiality test does not pass; the analytic path "
                "is not applicable, so only the event simulation is authoritative."
            )

        categories[category_name] = {
            "display_name": category.display_name,
            "required_skill": category.required_skill,
            "priority": category.priority,
            "sla_wait_minutes": category.sla_wait_minutes,
            "sla_target": category.sla_target,
            "analysis_requests": len(rows),
            "arrival_rate_per_hour": arrival_rate,
            "offered_load_erlangs": (
                arrival_rate * service["mean_minutes"] / 60.0
                if arrival_rate is not None and service["mean_minutes"] is not None
                else None
            ),
            "hourly_arrivals": _hourly_counts(rows, config),
            "interarrival_minutes": {
                "n": interarrival_ks["n"],
                "mean": interarrival_ks["mean"],
                "ks_exponential": interarrival_ks,
                "reason": arrival_reason,
            },
            "service_time": service,
            "service_test_reason": service_reason,
            "analytic_eligible": analytic_eligible,
            "method_decision": "analytic_cross_check" if analytic_eligible else "simulation_only",
            "decision_rationale": rationale,
        }

    eligible = [
        name for name, data in categories.items() if data["analytic_eligible"]
    ]
    ineligible = [
        name for name, data in categories.items() if not data["analytic_eligible"]
    ]
    return {
        "analysis_window": {
            "start": isoformat_in_zone(config.analysis_start, config.timezone),
            "end": isoformat_in_zone(config.analysis_end, config.timezone),
            "hours": config.analysis_hours,
        },
        "categories": categories,
        "analytic_eligible_categories": eligible,
        "simulation_only_categories": ineligible,
        "test_policy": {
            "alpha": config.exponentiality_alpha,
            "min_samples": config.min_test_samples,
            "smoothing_applied": False,
            "truncation_applied": False,
        },
        "assumption_notes": [
            "Rates are estimated directly from peak-window arrivals; no smoothing or truncation is applied.",
            "A category is analytic-eligible only when both interarrival and service KS tests pass.",
            "Passing tests makes Erlang C permissible as an approximation, not proof that the shared-skill system follows Erlang C.",
        ],
    }
