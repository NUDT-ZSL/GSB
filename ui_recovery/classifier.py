"""Template-aware classification into the four interactive categories."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .candidates import Candidate
from .class_dictionary import CANONICAL_CATEGORIES, CategoryDictionary, ClassTemplate
from .features import FeatureBundle
from .geometry import clamp


@dataclass
class Classification:
    category: str | None
    scores: dict[str, float]
    probabilities: dict[str, float]
    margin: float
    is_control: bool
    reason: str


def _template_prior(template: ClassTemplate, features: FeatureBundle) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []
    if template.aspect_min is not None and template.aspect_max is not None:
        span = max(0.05, template.aspect_max - template.aspect_min)
        if template.aspect_min <= features.aspect <= template.aspect_max:
            score += 1.15
            reasons.append("aspect_in_template")
        else:
            distance = (
                template.aspect_min - features.aspect
                if features.aspect < template.aspect_min
                else features.aspect - template.aspect_max
            )
            score -= min(1.35, 0.55 + distance / span)
            reasons.append("aspect_outside_template")
    if template.colors:
        distances = [
            float(np.linalg.norm(features.restored_fill_color - np.asarray(color, dtype=np.float32)))
            for color in template.colors
        ]
        nearest = min(distances) if distances else 999.0
        if nearest <= 52.0:
            score += 0.90 * (1.0 - nearest / 62.0)
            reasons.append("fill_color_template_match")
    marker = (template.marker or "").lower()
    fill_style = (template.fill_style or "").lower()
    if any(token in marker for token in ("chevron", "caret", "arrow", "triangle", "下箭头")):
        score += 1.8 * features.chevron_score
        reasons.append("chevron_marker_template")
    if any(token in marker for token in ("check", "tick", "勾", "checkmark")):
        if template.category == "checkbox":
            score += 0.8
        score += 1.3 * clamp(features.mark_fraction / 0.20)
        reasons.append("tick_marker_template")
    if any(token in fill_style for token in ("accent", "solid", "filled", "primary", "brand", "color")):
        if template.category == "button":
            score += 0.65
            reasons.append("accent_fill_template")
    if any(token in fill_style for token in ("neutral", "surface", "flat", "outline", "transparent")):
        if template.category in {"input", "dropdown"}:
            score += 0.48
            reasons.append("neutral_surface_template")
    return score, reasons


def classify_candidate(
    candidate: Candidate,
    features: FeatureBundle,
    dictionary: CategoryDictionary,
    config: dict[str, Any],
) -> Classification:
    cfg = config["classification"]
    aspect = features.aspect
    scores = {category: 0.75 for category in CANONICAL_CATEGORIES}
    reasons: dict[str, list[str]] = {category: [] for category in CANONICAL_CATEGORIES}

    # Checkbox: square-ish and compact. A selected checkbox can be accent-filled,
    # while an unselected one can have a very quiet interior.
    checkbox_shape = 1.0 - min(1.0, abs(np.log(max(aspect, 0.05) / 1.0)) / 0.55)
    if float(cfg["checkbox_min_aspect"]) <= aspect <= float(cfg["checkbox_max_aspect"]):
        scores["checkbox"] += 2.10
        reasons["checkbox"].append("square_aspect")
    elif aspect > 1.75:
        scores["checkbox"] -= 2.05
    if features.area_fraction <= 0.014:
        scores["checkbox"] += 0.85
        reasons["checkbox"].append("compact_area")
    else:
        scores["checkbox"] -= 0.70
    if features.mark_fraction >= 0.06:
        scores["checkbox"] += 1.55
        reasons["checkbox"].append("central_mark")
    if features.fill_saturation >= 0.25 and max(features.mark_bbox[2], features.mark_bbox[3]) > 0.12:
        scores["checkbox"] += 0.40
    scores["checkbox"] += 0.75 * clamp(checkbox_shape)

    # Button: wider than tall, stronger/filled surface and usually centered ink.
    if aspect >= float(cfg["button_min_aspect"]):
        scores["button"] += 1.10
        reasons["button"].append("horizontal_aspect")
    else:
        scores["button"] -= 0.55
    if 1.5 <= aspect <= 7.0:
        scores["button"] += 0.35
    if features.fill_saturation >= 0.23 or features.fill_distance_bg >= 32.0:
        scores["button"] += 1.30
        reasons["button"].append("distinct_filled_surface")
    if (
        0.34 <= features.central_ink_center_x <= 0.68
        and features.central_ink_width_ratio <= 0.82
    ):
        scores["button"] += 0.98
        reasons["button"].append("centered_content")
    if features.border_contrast >= 36.0:
        scores["button"] += 0.38
    if features.chevron_score >= 0.55:
        scores["button"] -= 1.65
    if features.fill_saturation < 0.12 and features.fill_distance_bg < 22.0 and features.content_width_ratio < 0.38:
        scores["button"] -= 0.45

    # Text input: elongated neutral rectangle; content begins at the left.
    if aspect >= float(cfg["input_min_aspect"]):
        scores["input"] += 1.48
        reasons["input"].append("elongated_aspect")
    else:
        scores["input"] -= 0.30
    if features.fill_saturation <= 0.25 or features.fill_distance_bg <= 35.0:
        scores["input"] += 0.70
        reasons["input"].append("neutral_surface")
    if features.central_ink_center_x <= 0.38 or features.ink_bbox[0] <= 0.12:
        scores["input"] += 0.66
        reasons["input"].append("left_aligned_content")
    elif 0.40 <= features.central_ink_center_x <= 0.64 and features.central_ink_width_ratio < 0.78:
        scores["input"] -= 0.52
    if features.ink_bbox[0] <= 0.20 and features.ink_bbox[0] + features.ink_bbox[2] < 0.88:
        scores["input"] += 0.30
    if features.chevron_score >= 0.55:
        scores["input"] -= 1.25
    if features.fill_saturation >= 0.38 and features.fill_distance_bg >= 55.0:
        scores["input"] -= 0.80

    # Dropdown: elongated control plus a compact right-edge indicator.
    if aspect >= float(cfg["dropdown_min_aspect"]):
        scores["dropdown"] += 0.78
        reasons["dropdown"].append("horizontal_aspect")
    else:
        scores["dropdown"] -= 0.25
    if features.chevron_score >= 0.40:
        scores["dropdown"] += 2.55 * features.chevron_score
        reasons["dropdown"].append("right_chevron_marker")
    else:
        scores["dropdown"] -= 0.55
    if features.right_ink_ratio <= 0.085:
        scores["dropdown"] += 0.25
    if features.fill_saturation <= 0.30:
        scores["dropdown"] += 0.30

    for category in CANONICAL_CATEGORIES:
        prior, prior_reasons = _template_prior(dictionary.get(category), features)
        scores[category] += prior
        reasons[category].extend(prior_reasons)

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_category, best_score = ordered[0]
    second_score = ordered[1][1]
    gap = best_score - second_score
    values = np.asarray([score for _, score in ordered], dtype=np.float32)
    values -= values.max()
    exp = np.exp(values / 0.72)
    probs = exp / exp.sum()
    probabilities = {category: float(prob) for (category, _), prob in zip(ordered, probs)}

    text_like = (
        features.fill_uniformity < 0.62
        and features.ink_ratio >= 0.18
        and features.content_width_ratio >= 0.45
    )
    control_plausible = (
        candidate.border_coverage >= 0.18
        or candidate.fill_ratio >= 0.58
        or features.fill_uniformity >= 0.62
    ) and not text_like
    shape_plausible = 0.48 <= aspect <= 13.5 and features.width >= 6 and features.height >= 6
    is_control = bool(shape_plausible and control_plausible and best_score >= 1.78)
    if not shape_plausible:
        reason = "shape_outside_control_priors"
    elif text_like:
        reason = "text_like_ink_distribution"
    elif not control_plausible:
        reason = "insufficient_rectangle_support"
    elif best_score < 1.78:
        reason = "class_score_below_control_threshold"
    else:
        reason = "accepted"
    margin = clamp(gap / 1.55)
    return Classification(
        category=best_category if is_control else None,
        scores={key: float(value) for key, value in scores.items()},
        probabilities=probabilities,
        margin=margin,
        is_control=is_control,
        reason=reason,
    )
