"""Topic matching, cold-start priors and deterministic UCB values."""

from __future__ import annotations

from datetime import date

import numpy as np

from .config import ExplorationConfig
from .models import Query, Resource

_ROUND_DIGITS = 8


def rounded(value: float) -> float:
    return round(float(value), _ROUND_DIGITS)


def topic_match(resource: Resource, query: Query, config: ExplorationConfig) -> dict:
    body_match = resource.body_part in query.body_parts
    matched_signs = [sign for sign in query.signs if sign in resource.signs]

    body_component = 1.0 if body_match else 0.0
    sign_component = len(matched_signs) / len(query.signs)
    weight_sum = config.body_weight + config.sign_weight
    theme_score = (
        config.body_weight * body_component
        + config.sign_weight * sign_component
    ) / weight_sum

    related = bool(body_match and matched_signs and theme_score >= config.relevance_floor)
    return {
        "body_match": body_match,
        "body_match_score": rounded(body_component),
        "matched_body_parts": [resource.body_part] if body_match else [],
        "matched_signs": matched_signs,
        "matched_topics": matched_signs,
        "sign_match_score": rounded(sign_component),
        "theme_match_score": rounded(theme_score),
        "related": related,
    }


def cold_start_prior(
    resource: Resource,
    query_date: date,
    exposure_count: int,
    config: ExplorationConfig,
) -> dict | None:
    if exposure_count != 0:
        return None
    age_days = max((query_date - resource.uploaded_at).days, 0)
    half_life = config.freshness_half_life_days
    freshness = 0.5 ** (age_days / half_life)
    prior_weight_sum = config.quality_weight + config.freshness_weight
    prior_score = (
        config.quality_weight * resource.quality_score
        + config.freshness_weight * freshness
    ) / prior_weight_sum
    return {
        "resource_id": resource.resource_id,
        "prior_score": rounded(prior_score),
        "prior_weight": config.prior_mix,
        "quality_score": rounded(resource.quality_score),
        "quality_component": rounded(
            config.quality_weight * resource.quality_score / prior_weight_sum
        ),
        "freshness": rounded(freshness),
        "freshness_component": rounded(
            config.freshness_weight * freshness / prior_weight_sum
        ),
        "age_days": age_days,
    }


def ranking_score(
    theme_score: float,
    prior: dict | None,
    config: ExplorationConfig,
) -> float:
    if prior is None:
        return rounded(theme_score)
    return rounded(
        (1.0 - config.prior_mix) * theme_score
        + config.prior_mix * prior["prior_score"]
    )


def confidence_bound(exposure_count: int, total_exposures: int) -> float:
    """A deterministic finite-sample confidence width for the UCB term."""

    width = np.sqrt(np.log(total_exposures + 2.0) / (exposure_count + 1.0))
    return rounded(min(float(width), 1.0))
