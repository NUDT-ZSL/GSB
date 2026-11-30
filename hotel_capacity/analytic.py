from __future__ import annotations

import math
from typing import Any

from .config import AppConfig
from .models import Shift


def erlang_c(
    offered_load: float, servers: int, mean_service_minutes: float = 1.0
) -> dict[str, float] | None:
    if servers <= 0:
        return None
    if offered_load < 0:
        raise ValueError("offered_load must be non-negative")
    utilization = offered_load / servers
    if offered_load >= servers:
        return {
            "wait_probability": 1.0,
            "mean_wait_minutes": math.inf,
            "utilization": utilization,
        }
    if offered_load == 0:
        return {
            "wait_probability": 0.0,
            "mean_wait_minutes": 0.0,
            "utilization": 0.0,
        }

    term = 1.0
    partial_sum = 1.0
    for count in range(1, servers):
        term *= offered_load / count
        partial_sum += term
    term *= offered_load / servers
    contribution = term * servers / (servers - offered_load)
    denominator = partial_sum + contribution
    wait_probability = contribution / denominator
    return {
        "wait_probability": wait_probability,
        "mean_wait_minutes": (
            wait_probability * mean_service_minutes / (servers - offered_load)
        ),
        "utilization": utilization,
    }


def wait_quantile_minutes(
    probability: float,
    wait_probability: float,
    servers: int,
    offered_load: float,
    mean_service_minutes: float,
) -> float:
    if probability <= 1.0 - wait_probability or wait_probability <= 0:
        return 0.0
    if servers <= offered_load:
        return math.inf
    service_hours = mean_service_minutes / 60.0
    return -service_hours / (servers - offered_load) * math.log(
        (1.0 - probability) / wait_probability
    ) * 60.0


def sla_attainment_minutes(
    threshold_minutes: float,
    wait_probability: float,
    servers: int,
    offered_load: float,
    mean_service_minutes: float,
) -> float:
    if servers <= offered_load:
        return 0.0
    if wait_probability <= 0:
        return 1.0
    service_hours = mean_service_minutes / 60.0
    wait_tail = wait_probability * math.exp(
        -(servers - offered_load) * (threshold_minutes / 60.0) / service_hours
    )
    return max(0.0, min(1.0, 1.0 - wait_tail))


def _overlap_minutes(
    shift: Shift, start_minutes: float, end_minutes: float
) -> float:
    return max(
        0.0,
        min(shift.end_minutes, end_minutes)
        - max(shift.start_minutes, start_minutes),
    )


def staffing_for_interval(
    shifts: list[Shift],
    start_minutes: float,
    end_minutes: float,
    skill: str | None = None,
) -> dict[str, float]:
    start = start_minutes
    end = end_minutes
    duration = end - start
    total_agent_minutes = sum(
        _overlap_minutes(shift, start, end) * shift.headcount for shift in shifts
    )
    capable_agent_minutes = sum(
        _overlap_minutes(shift, start, end) * shift.headcount
        for shift in shifts
        if skill is None or skill in shift.skills
    )
    average_total = total_agent_minutes / duration if duration > 0 else 0.0
    average_capable = capable_agent_minutes / duration if duration > 0 else 0.0
    return {
        "average_active_agents": average_total,
        "average_skill_capable_agents": average_capable,
        "skill_availability_ratio": (
            average_capable / average_total if average_total > 0 else 0.0
        ),
    }


def staffing_at_window(
    shifts: list[Shift], config: AppConfig, skill: str | None = None
) -> dict[str, float]:
    return staffing_for_interval(
        shifts,
        config.analysis_origin_minutes,
        config.analysis_end_minutes,
        skill,
    )


def minimum_analytic_servers(
    offered_load: float,
    mean_service_minutes: float,
    sla_wait_minutes: float,
    sla_target: float,
    maximum: int = 500,
) -> int | None:
    if offered_load <= 0:
        return 0
    start = max(1, int(math.floor(offered_load)) + 1)
    for servers in range(start, maximum + 1):
        result = erlang_c(offered_load, servers, mean_service_minutes)
        if result is None:
            continue
        attainment = sla_attainment_minutes(
            sla_wait_minutes,
            result["wait_probability"],
            servers,
            offered_load,
            mean_service_minutes,
        )
        if attainment >= sla_target - 1e-12:
            return servers
    return None


def analytic_results(
    demand: dict[str, Any], shifts: list[Shift], config: AppConfig
) -> dict[str, Any]:
    categories: dict[str, Any] = {}
    not_applicable: list[dict[str, Any]] = []
    for category_name, category in config.categories.items():
        category_demand = demand["categories"][category_name]
        if not category_demand["analytic_eligible"]:
            not_applicable.append(
                {
                    "category": category_name,
                    "reason": (
                        "not analytic-eligible: interarrival and/or service-duration "
                        "exponentiality test failed or sample is insufficient"
                    ),
                    "interarrival_reason": category_demand["interarrival_minutes"]["reason"],
                    "service_reason": category_demand["service_test_reason"],
                }
            )
            continue

        rate = category_demand["arrival_rate_per_hour"]
        mean_service = category_demand["service_time"]["mean_minutes"]
        if rate is None or mean_service is None or rate <= 0:
            not_applicable.append(
                {
                    "category": category_name,
                    "reason": "zero peak demand or undefined service mean",
                }
            )
            continue

        staffing = staffing_at_window(shifts, config, category.required_skill)
        shared_seats = int(round(staffing["average_active_agents"]))
        effective_servers = max(
            1,
            int(
                round(
                    staffing["average_active_agents"]
                    * staffing["skill_availability_ratio"]
                )
            ),
        )
        offered_load = rate * mean_service / 60.0
        current = erlang_c(offered_load, effective_servers, mean_service)
        if current is None:
            not_applicable.append(
                {
                    "category": category_name,
                    "reason": "no effective analytic capacity at the analysis window",
                }
            )
            continue
        wait_probability = current["wait_probability"]
        quantiles = {
            f"p{int(probability * 100)}": wait_quantile_minutes(
                probability,
                wait_probability,
                effective_servers,
                offered_load,
                mean_service,
            )
            for probability in (0.5, 0.90, 0.95)
        }
        attainment = sla_attainment_minutes(
            category.sla_wait_minutes,
            wait_probability,
            effective_servers,
            offered_load,
            mean_service,
        )
        required_effective = minimum_analytic_servers(
            offered_load,
            mean_service,
            category.sla_wait_minutes,
            category.sla_target,
        )
        ratio = staffing["skill_availability_ratio"]
        required_total = (
            int(math.ceil(required_effective / ratio))
            if required_effective is not None and ratio > 0
            else None
        )
        categories[category_name] = {
            "arrival_rate_per_hour": rate,
            "mean_service_minutes": mean_service,
            "offered_load_erlangs": offered_load,
            "shared_capacity_seats_average": shared_seats,
            "skill_availability_ratio": ratio,
            "effective_servers": effective_servers,
            "wait_probability": wait_probability,
            "mean_wait_minutes": current["mean_wait_minutes"],
            "wait_quantiles_minutes": quantiles,
            "sla_wait_minutes": category.sla_wait_minutes,
            "sla_target": category.sla_target,
            "sla_attainment": attainment,
            "sla_met": attainment >= category.sla_target - 1e-12,
            "required_effective_servers": required_effective,
            "required_total_seat_equivalent": required_total,
            "current_deficit_effective_servers": (
                max(0, required_effective - effective_servers)
                if required_effective is not None
                else None
            ),
            "caveats": [
                "Erlang C assumes Poisson arrivals, exponential service, and a single pooled class.",
                "Skill capacity is approximated as total peak seats times the skill-available ratio.",
                "Multi-class queueing, shift boundaries, and non-exponential residuals are not represented.",
                "This is a cross-check only; DES remains authoritative.",
            ],
        }
    return {
        "categories": categories,
        "not_applicable": not_applicable,
        "formula": (
            "P(wait>0)=C(c,a); P(W>t|wait)=exp(-(c-a)t/E[S]); "
            "quantile solved analytically for each p"
        ),
        "source": "Erlang C with skill-availability capacity scaling",
    }
