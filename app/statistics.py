from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, Iterable, Sequence

import numpy as np


NORMAL = NormalDist()


@dataclass(frozen=True)
class MetricSpec:
    key: str
    aliases: tuple[str, ...]
    kind: str
    unit: str
    better_direction: str
    default_minimum: float | None
    default_maximum: float | None


METRIC_SPECS: tuple[MetricSpec, ...] = (
    MetricSpec(
        key="effluent_cod",
        aliases=(
            "effluent_cod",
            "cod",
            "cod_mg_l",
            "出水cod",
            "出水_cod",
            "出水cod浓度",
        ),
        kind="continuous",
        unit="mg/L",
        better_direction="lower",
        default_minimum=0.0,
        default_maximum=1000.0,
    ),
    MetricSpec(
        key="ammonia_nitrogen",
        aliases=(
            "ammonia_nitrogen",
            "ammonia",
            "nh3_n",
            "nh3-n",
            "nh4_n",
            "ammonia-n",
            "氨氮",
            "出水氨氮",
            "氨氮浓度",
            "出水氨氮浓度",
            "ammonia_mg_l",
        ),
        kind="continuous",
        unit="mg/L",
        better_direction="lower",
        default_minimum=0.0,
        default_maximum=200.0,
    ),
    MetricSpec(
        key="dosage",
        aliases=(
            "dosage",
            "chemical_dosage",
            "drug_consumption",
            "chemical_consumption",
            "ton_water_dosage",
            "kg_per_ton",
            "吨水药耗",
            "吨水药耗kg",
            "吨水药剂消耗",
            "药耗",
            "dosage_per_ton",
        ),
        kind="continuous",
        unit="kg/10^3m3",
        better_direction="lower",
        default_minimum=0.0,
        default_maximum=100000.0,
    ),
    MetricSpec(
        key="compliance",
        aliases=(
            "compliance",
            "effluent_compliance",
            "outlet_compliance",
            "qualified_rate",
            "出水达标",
            "出水达标率",
            "达标率",
            "达标",
        ),
        kind="proportion",
        unit="ratio",
        better_direction="higher",
        default_minimum=0.0,
        default_maximum=1.0,
    ),
    MetricSpec(
        key="alarm",
        aliases=(
            "alarm",
            "exceedance_alarm",
            "over_limit_alarm",
            "exceedance_rate",
            "超标报警",
            "超标报警率",
            "报警率",
            "超标",
        ),
        kind="proportion",
        unit="ratio",
        better_direction="lower",
        default_minimum=0.0,
        default_maximum=1.0,
    ),
)

METRIC_BY_NAME: dict[str, MetricSpec] = {}
for _spec in METRIC_SPECS:
    for _alias in _spec.aliases:
        METRIC_BY_NAME[_alias.casefold()] = _spec

CRITICAL_METRICS: tuple[str, ...] = ("compliance", "alarm", "dosage")


def normalize_metric_name(value: Any) -> MetricSpec | None:
    if not isinstance(value, str):
        return None
    return METRIC_BY_NAME.get(value.strip().casefold())


def stable_number(value: Any, digits: int = 10) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    rounded = round(numeric, digits)
    return 0.0 if rounded == 0 else rounded


def stable_significant(value: Any, digits: int = 12) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    if numeric == 0.0:
        return 0.0
    return float(f"{numeric:.{digits}g}")


def normal_two_sided_p_value(z_value: float) -> float:
    # erfc avoids catastrophic cancellation in the upper normal tail.
    return max(0.0, min(1.0, math.erfc(abs(z_value) / math.sqrt(2.0))))


def confidence_z(confidence_level: float) -> float:
    return NORMAL.inv_cdf(1.0 - (1.0 - confidence_level) / 2.0)


def _mean_std(values: Sequence[float]) -> tuple[float, float | None]:
    # Sorting makes the result independent of event ingestion order.
    ordered_array = np.sort(
        np.asarray([float(value) for value in values], dtype=np.float64)
    )
    ordered = ordered_array.tolist()
    count = len(ordered)
    mean = math.fsum(ordered) / count
    if count < 2:
        return mean, None
    squared_deviations = np.square(ordered_array - mean).tolist()
    variance = math.fsum(squared_deviations) / (count - 1)
    return mean, math.sqrt(max(0.0, variance))


def summarize_group(
    values: Iterable[float],
    spec: MetricSpec,
    minimum_samples_per_group: int,
) -> dict[str, Any]:
    samples = [float(value) for value in values]
    count = len(samples)
    if count == 0:
        return {
            "n": 0,
            "mean": None,
            "standard_error": None,
            "variance": None,
        }

    mean, sample_std = _mean_std(samples)
    variance: float | None
    standard_error: float | None
    if spec.kind == "proportion":
        variance = mean * (1.0 - mean)
        standard_error = math.sqrt(variance / count)
    else:
        variance = None if sample_std is None else sample_std**2
        standard_error = (
            None if sample_std is None else sample_std / math.sqrt(count)
        )

    if count < minimum_samples_per_group:
        standard_error = None

    return {
        "n": count,
        "mean": stable_number(mean),
        "standard_error": stable_number(standard_error),
        "variance": stable_number(variance),
    }


def effect_and_interval(
    control_values: Sequence[float],
    treatment_values: Sequence[float],
    spec: MetricSpec,
    minimum_samples_per_group: int,
    confidence_level: float,
) -> dict[str, Any]:
    control = summarize_group(
        control_values, spec, minimum_samples_per_group
    )
    treatment = summarize_group(
        treatment_values, spec, minimum_samples_per_group
    )

    minimum_n = min(control["n"], treatment["n"])
    reason: str | None = None
    if minimum_n == 0:
        reason = "no_samples_in_one_or_both_groups"
    elif minimum_n < minimum_samples_per_group:
        reason = "insufficient_samples_per_group"
    elif control["standard_error"] is None or treatment["standard_error"] is None:
        reason = "standard_error_unavailable"

    effect: float | None = None
    standard_error: float | None = None
    interval: dict[str, Any] | None = None
    z_value: float | None = None
    p_value: float | None = None
    direction = "undetermined"

    if reason is None:
        effect = float(treatment["mean"]) - float(control["mean"])
        standard_error = math.sqrt(
            float(control["standard_error"]) ** 2
            + float(treatment["standard_error"]) ** 2
        )
        if standard_error > 0.0 and math.isfinite(standard_error):
            critical = confidence_z(confidence_level)
            lower = effect - critical * standard_error
            upper = effect + critical * standard_error
            interval = {
                "level": stable_number(confidence_level),
                "lower": stable_number(lower),
                "upper": stable_number(upper),
            }
            z_value = effect / standard_error
            p_value = normal_two_sided_p_value(z_value)
            if effect < 0:
                direction = (
                    "treatment_better"
                    if spec.better_direction == "lower"
                    else "control_better"
                )
            elif effect > 0:
                direction = (
                    "treatment_better"
                    if spec.better_direction == "higher"
                    else "control_better"
                )
            else:
                direction = "no_difference"
        elif math.isfinite(standard_error) and abs(effect) <= 1e-15:
            interval = {
                "level": stable_number(confidence_level),
                "lower": 0.0,
                "upper": 0.0,
            }
            z_value = 0.0
            p_value = 1.0
            direction = "no_difference"
        else:
            # All observations within each group are identical, but the group
            # means differ. The observed difference has zero sampling variance.
            interval = {
                "level": stable_number(confidence_level),
                "lower": stable_number(effect),
                "upper": stable_number(effect),
            }
            z_value = None
            p_value = 0.0
            if effect < 0:
                direction = (
                    "treatment_better"
                    if spec.better_direction == "lower"
                    else "control_better"
                )
            else:
                direction = (
                    "treatment_better"
                    if spec.better_direction == "higher"
                    else "control_better"
                )

    return {
        "control": control,
        "treatment": treatment,
        "effect": stable_number(effect),
        "standard_error": stable_number(standard_error),
        "confidence_interval": interval,
        "z": stable_number(z_value),
        "p_value": stable_significant(p_value, 12),
        "direction": direction,
        "eligible": reason is None,
        "undetermined_reason": reason,
    }


def cumulative_alpha_spent(
    look: int,
    alpha: float,
    spending_function: str,
    max_looks: int,
    explicit_schedule: Sequence[float] | None = None,
) -> tuple[float, float]:
    """Return (cumulative alpha, incremental alpha) for a sequential look."""

    if look < 1:
        look = 1

    def schedule_value(index: int) -> float:
        index = max(1, index)
        if explicit_schedule:
            schedule = [float(value) for value in explicit_schedule]
            selected = schedule[min(index, len(schedule)) - 1]
            return max(0.0, min(alpha, selected))

        information_fraction = min(index / max_looks, 1.0)
        function = spending_function.casefold().replace("-", "_")
        if function in {"obrien_fleming", "obf", "lan_demets_obrien_fleming"}:
            z_alpha = NORMAL.inv_cdf(1.0 - alpha / 2.0)
            spent = 2.0 * (
                1.0 - NORMAL.cdf(z_alpha / math.sqrt(information_fraction))
            )
        elif function in {"pocock", "lan_demets_pocock"}:
            spent = alpha * math.log(
                1.0 + (math.e - 1.0) * information_fraction
            )
        elif function in {"linear", "linear_alpha"}:
            spent = alpha * information_fraction
        elif function in {"constant", "none", "fixed"}:
            spent = alpha
        else:
            raise ValueError(f"unsupported spending function: {spending_function}")
        return max(0.0, min(alpha, spent))

    cumulative = schedule_value(look)
    previous = schedule_value(look - 1) if look > 1 else 0.0
    return cumulative, max(0.0, cumulative - previous)


def sequential_test(
    result: dict[str, Any],
    look: int,
    alpha: float,
    alpha_spent: float,
    incremental_alpha: float,
) -> dict[str, Any]:
    p_value = result["p_value"]
    crossed = bool(
        result["eligible"]
        and alpha_spent > 0.0
        and p_value is not None
        and float(p_value) <= alpha_spent + 1e-15
    )
    boundary_z = (
        NORMAL.inv_cdf(1.0 - alpha_spent / 2.0)
        if 0.0 < alpha_spent < 1.0
        else None
    )

    return {
        "look": look,
        "alpha_cumulative_spent": stable_number(alpha_spent, 12),
        "alpha_incremental_spent": stable_number(incremental_alpha, 12),
        "alpha_threshold": stable_number(alpha_spent, 12),
        "critical_boundary_z": stable_number(boundary_z, 12),
        "critical_boundary_p": stable_number(alpha_spent, 12),
        "p_value": result["p_value"],
        "crossed": crossed,
        "boundary_crossed": crossed,
        "status": (
            "boundary_crossed"
            if crossed
            else ("undetermined" if not result["eligible"] else "continue")
        ),
    }
