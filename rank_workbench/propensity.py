"""Random-exposure-only position propensity estimation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any, Iterable

from .models import Exposure, PreparedDataset


@dataclass(frozen=True)
class PositionBucket:
    bucket_id: str
    position_min: int
    position_max: int | None
    basis: str
    exposures: int
    click_observations: int
    missing_click_records: int
    clicks: int
    propensity: float | None
    observed_click_rate: float | None
    observed_click_rate_ci_low: float | None
    observed_click_rate_ci_high: float | None
    reference_bucket_id: str | None
    ci_low: float | None
    ci_high: float | None
    ci_width: float | None
    unstable: bool
    stability: str
    stability_reasons: tuple[str, ...]

    def as_record(self) -> dict[str, Any]:
        return {
            "bucket_id": self.bucket_id,
            "position_min": self.position_min,
            "position_max": self.position_max,
            "basis": self.basis,
            "random_exposures": self.exposures,
            "click_observations": self.click_observations,
            "missing_click_records": self.missing_click_records,
            "clicks": self.clicks,
            "propensity": self.propensity,
            "propensity_reference_bucket": self.reference_bucket_id,
            "propensity_definition": "bucket random-exposure click rate / reference bucket click rate",
            "observed_random_click_rate": self.observed_click_rate,
            "observed_random_click_rate_ci": [
                self.observed_click_rate_ci_low,
                self.observed_click_rate_ci_high,
            ],
            "confidence_interval": [self.ci_low, self.ci_high],
            "ci_width": self.ci_width,
            "unstable": self.unstable,
            "stability": self.stability,
            "stability_reasons": list(self.stability_reasons),
            "estimation_basis": "random exposure subset only",
            "smoothing": "Jeffreys prior (0.5, 0.5) for the inverse-weight estimate",
        }


def _bucket_specs(
    bucket_edges: Iterable[int],
) -> list[tuple[str, int, int | None, str]]:
    edges = [int(edge) for edge in bucket_edges]
    previous = 0
    specs = []
    for edge in edges:
        if edge <= previous:
            raise ValueError("bucket edges must be strictly increasing positive integers")
        specs.append(
            (
                f"pos_{previous + 1}_{edge}",
                previous + 1,
                edge,
                f"positions {previous + 1}-{edge}",
            )
        )
        previous = edge
    specs.append(
        (
            f"pos_{previous + 1}_plus",
            previous + 1,
            None,
            f"positions {previous + 1}+",
        )
    )
    return specs


def bucket_for_position(
    position: int,
    bucket_edges: Iterable[int] = (2, 5, 10),
) -> tuple[str, int, int | None, str]:
    for spec in _bucket_specs(bucket_edges):
        if spec[2] is None or position <= spec[2]:
            return spec
    raise AssertionError("unreachable")


def _wilson_interval(
    clicks: int,
    observations: int,
    confidence: float,
) -> tuple[float | None, float | None, float | None]:
    if observations <= 0:
        return None, None, None
    z = NormalDist().inv_cdf(1.0 - (1.0 - confidence) / 2.0)
    p_hat = clicks / observations
    denominator = 1.0 + z * z / observations
    center = (p_hat + z * z / (2.0 * observations)) / denominator
    margin = (
        z
        * math.sqrt(
            p_hat * (1.0 - p_hat) / observations
            + z * z / (4.0 * observations * observations)
        )
        / denominator
    )
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return low, high, high - low


def estimate_propensities(
    dataset: PreparedDataset,
    bucket_edges: Iterable[int] = (2, 5, 10),
    confidence: float = 0.95,
    min_samples: int = 30,
) -> list[PositionBucket]:
    """Estimate propensities using only randomized exposures.

    Missing click fields remain visible in the statistics but cannot contribute
    a click outcome. They are therefore removed only from the click-rate
    denominator, never from the exposure audit count.
    """

    random_rows = dataset.random_exposures
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")
    raw_stats = []
    for bucket_id, position_min, position_max, basis in _bucket_specs(bucket_edges):
        rows = [
            row
            for row in random_rows
            if row.position >= position_min
            and (position_max is None or row.position <= position_max)
        ]
        known = [row for row in rows if not row.click_missing]
        clicks = sum(1 for row in known if row.clicked)
        observations = len(known)
        missing = len(rows) - observations
        observed_click_rate = (
            (clicks + 0.5) / (observations + 1.0) if observations else None
        )
        ci_low, ci_high, ci_width = _wilson_interval(
            clicks, observations, confidence
        )
        raw_stats.append(
            {
                "bucket_id": bucket_id,
                "position_min": position_min,
                "position_max": position_max,
                "basis": basis,
                "rows": rows,
                "clicks": clicks,
                "observations": observations,
                "missing": missing,
                "smoothed_click_rate": observed_click_rate,
                "raw_rates": (clicks / observations if observations else None),
                "ci_low": ci_low,
                "ci_high": ci_high,
                "ci_width": ci_width,
            }
        )

    reference = next(
        (
            stat
            for stat in raw_stats
            if stat["observations"] > 0
            and stat["raw_rates"] is not None
            and stat["raw_rates"] > 0
        ),
        None,
    )
    reference_rate = (
        float(reference["smoothed_click_rate"]) if reference is not None else None
    )
    reference_id = reference["bucket_id"] if reference is not None else None

    buckets = []
    for stat in raw_stats:
        reasons: list[str] = []
        if reference is None:
            reasons.append(
                "no reference bucket has a positive random-exposure click rate"
            )
        elif reference["observations"] < min_samples:
            reasons.append(
                f"reference bucket has only {reference['observations']} click observations"
            )
        propensity = None
        relative_ci_low = None
        relative_ci_high = None
        relative_ci_width = None
        if (
            reference_rate is not None
            and reference_rate > 0
            and stat["smoothed_click_rate"] is not None
        ):
            propensity = float(stat["smoothed_click_rate"] / reference_rate)
            if stat["bucket_id"] == reference_id:
                relative_ci_low, relative_ci_high = 1.0, 1.0
            elif (
                stat["ci_low"] is not None
                and stat["ci_high"] is not None
                and reference["ci_low"] is not None
                and reference["ci_high"] is not None
                and reference["ci_high"] > 0
            ):
                relative_ci_low = stat["ci_low"] / reference["ci_high"]
                relative_ci_high = stat["ci_high"] / max(
                    reference["ci_low"], 1e-12
                )
            if relative_ci_low is not None and relative_ci_high is not None:
                relative_ci_width = relative_ci_high - relative_ci_low

        observations = int(stat["observations"])
        missing = int(stat["missing"])
        if observations < min_samples:
            reasons.append(
                f"only {observations} click observations; minimum is {min_samples}"
            )
        if relative_ci_width is not None and relative_ci_width > 0.25:
            reasons.append(
                f"relative-propensity interval width {relative_ci_width:.3f} exceeds 0.25"
            )
        if stat["rows"] and missing / len(stat["rows"]) > 0.20:
            reasons.append(
                f"missing click ratio {missing / len(stat['rows']):.3f} exceeds 0.20"
            )
        if observations == 0:
            stability = "unusable"
        elif observations < min_samples:
            stability = "low"
        elif reasons:
            stability = "medium"
        else:
            stability = "high"
        buckets.append(
            PositionBucket(
                bucket_id=stat["bucket_id"],
                position_min=stat["position_min"],
                position_max=stat["position_max"],
                basis=stat["basis"],
                exposures=len(stat["rows"]),
                click_observations=observations,
                missing_click_records=missing,
                clicks=int(stat["clicks"]),
                propensity=float(propensity) if propensity is not None else None,
                observed_click_rate=(
                    float(stat["smoothed_click_rate"])
                    if stat["smoothed_click_rate"] is not None
                    else None
                ),
                observed_click_rate_ci_low=stat["ci_low"],
                observed_click_rate_ci_high=stat["ci_high"],
                reference_bucket_id=reference_id,
                ci_low=relative_ci_low,
                ci_high=relative_ci_high,
                ci_width=relative_ci_width,
                unstable=bool(reasons),
                stability=stability,
                stability_reasons=tuple(reasons),
            )
        )
    return buckets


def propensity_report(
    buckets: list[PositionBucket],
    dataset: PreparedDataset,
    bucket_edges: Iterable[int],
    confidence: float,
    min_samples: int,
) -> dict[str, Any]:
    return {
        "estimation_source": "random exposure subset only",
        "full_log_used_for_estimation": False,
        "random_exposure_rows": len(dataset.random_exposures),
        "all_exposure_rows": len(dataset.exposures),
        "confidence_level": confidence,
        "bucket_edges": list(bucket_edges),
        "minimum_click_observations": min_samples,
        "confidence_interval_method": "Wilson score interval",
        "propensity_scale": (
            "relative to the first bucket with a positive random-exposure click rate"
        ),
        "identifiability_note": (
            "randomized click rates identify relative, not absolute, position "
            "propensity because the click probability also contains the "
            "candidate set's mean relevance"
        ),
        "buckets": [bucket.as_record() for bucket in buckets],
    }


def bucket_lookup(
    buckets: list[PositionBucket],
) -> dict[str, PositionBucket]:
    return {bucket.bucket_id: bucket for bucket in buckets}


def weight_for_exposure(
    exposure: Exposure,
    buckets: list[PositionBucket],
    bucket_edges: Iterable[int] = (2, 5, 10),
) -> dict[str, Any] | None:
    bucket_id, position_min, position_max, basis = bucket_for_position(
        exposure.position, bucket_edges
    )
    bucket = bucket_lookup(buckets).get(bucket_id)
    if bucket is None or bucket.propensity is None or bucket.propensity <= 0:
        return None
    return {
        "position_bucket": bucket_id,
        "bucket_position_min": position_min,
        "bucket_position_max": position_max,
        "bucket_basis": basis,
        "propensity": bucket.propensity,
        "weight": 1.0 / bucket.propensity,
        "weight_source": (
            f"inverse random-exposure propensity for bucket {bucket_id}"
        ),
        "bucket_confidence_interval": [bucket.ci_low, bucket.ci_high],
        "bucket_stability": bucket.stability,
    }
