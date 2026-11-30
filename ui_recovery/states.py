"""Independent multi-label state decisions with traceable local evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .features import FeatureBundle
from .geometry import clamp


@dataclass
class StateDecision:
    labels: dict[str, bool]
    scores: dict[str, float]
    evidence: dict[str, dict[str, Any]]
    margin: float
    ambiguity_reasons: list[str] = field(default_factory=list)


def _baseline_ratio(value: float, baseline: float, floor: float) -> float:
    return clamp(value / max(floor, baseline))


def decide_states(
    features: FeatureBundle,
    category: str,
    baseline: dict[str, float],
    config: dict[str, Any],
) -> StateDecision:
    state_cfg = config["states"]
    border_baseline = float(baseline.get("border_contrast", 32.0))
    ink_baseline = float(baseline.get("ink_contrast", 50.0))
    fill_baseline = float(baseline.get("fill_distance_bg", 28.0))
    border_ratio = _baseline_ratio(features.border_contrast, border_baseline, 10.0)
    ink_ratio = _baseline_ratio(features.ink_contrast, ink_baseline, 18.0)
    fill_ratio = _baseline_ratio(features.fill_distance_bg, fill_baseline, 12.0)

    # Disabled controls fade both their border and their filled surface. Empty
    # enabled inputs also have little ink, so ink is deliberately a minor,
    # independent channel rather than the primary signal.
    low_border_relative = clamp(1.0 - border_ratio)
    low_border_absolute = clamp(1.0 - features.border_contrast / 27.0)
    low_fill = clamp(1.0 - fill_ratio)
    low_ink = clamp(1.0 - ink_ratio)
    disabled_score = clamp(
        0.43 * low_border_relative
        + 0.20 * low_border_absolute
        + 0.23 * low_fill
        + 0.14 * low_ink
    )
    # A strong, crisp border is sufficient to mark a control enabled even when
    # it has no text (for example an empty input).
    if border_ratio >= 0.88 and features.neutral_border_contrast >= 19.0:
        disabled_score *= 0.46
    # Scene-relative ratios are distorted when an image contains a mixture of
    # neutral outline controls and saturated filled buttons. A crisp local
    # border is therefore retained as an independent enabled signal.
    if features.neutral_border_contrast >= 80.0 and fill_ratio >= 0.55:
        disabled_score *= 0.38
    if fill_ratio < 0.66 and features.neutral_border_contrast < 80.0:
        disabled_score = max(disabled_score, clamp(0.62 + (0.66 - fill_ratio) * 0.55))
    disabled = disabled_score >= float(state_cfg["disabled_min_score"])
    enabled = not disabled

    min_band = float(state_cfg.get("focus_min_band_px", 2.0))
    focus_band_score = clamp((features.border_width_px - 1.0) / 1.5)
    focus_eligible = (
        features.outer_accent_fraction >= 0.095
        or features.outer_contrast >= 14.0
        or (
            features.fill_saturation < 0.30
            and features.border_accent_fraction >= 0.10
            and features.border_width_px >= 1.5
        )
        or (
            features.fill_saturation >= 0.30
            and features.border_accent_fraction >= 0.25
            and features.border_width_px >= 3.8
        )
    )
    if features.overlay_alpha > 0.04 and features.outer_accent_fraction < 0.24:
        focus_eligible = False
    focus_score_raw = clamp(
        0.45 * clamp(features.outer_accent_fraction / 0.26)
        + 0.35 * focus_band_score
        + 0.10 * clamp(features.outer_contrast / 32.0)
        + 0.12 * clamp(features.border_accent_fraction / 0.30)
        + 0.10 * clamp(features.border_saturation / 0.45)
    )
    focus_score = focus_score_raw if focus_eligible else min(focus_score_raw, 0.16)
    # A normal accent-filled button is not automatically focused: focus needs
    # either a highlighted surrounding band or an outer halo.
    if features.outer_accent_fraction < 0.035 and features.border_width_px < min_band:
        focus_score *= 0.55
    focused = focus_score >= float(state_cfg["focus_min_score"])

    if category == "checkbox":
        mark_strength = clamp(features.mark_fraction / 0.20)
        mark_center = 1.0 - clamp(
            abs((features.mark_bbox[0] + features.mark_bbox[2] / 2.0) - 0.5) * 1.6
        )
        selected_score = clamp(
            0.68 * mark_strength
            + 0.22 * clamp(features.accent_fraction / 0.30)
            + 0.10 * mark_center
        )
        selected = selected_score >= float(state_cfg["selected_min_score"])
    else:
        # For non-checkbox controls there is no reliable local evidence of a
        # persistent "selected" semantic in a static screenshot.
        selected_score = 0.0
        selected = False

    disabled_margin = clamp(
        abs(disabled_score - float(state_cfg["disabled_min_score"]))
        / max(float(state_cfg["disabled_min_score"]), 1.0 - float(state_cfg["disabled_min_score"]))
    )
    focus_margin = clamp(
        abs(focus_score - float(state_cfg["focus_min_score"]))
        / max(float(state_cfg["focus_min_score"]), 1.0 - float(state_cfg["focus_min_score"]))
    )
    selected_margin = (
        clamp(
            abs(selected_score - float(state_cfg["selected_min_score"]))
            / max(float(state_cfg["selected_min_score"]), 1.0 - float(state_cfg["selected_min_score"]))
        )
        if category == "checkbox"
        else 1.0
    )
    margin = min(disabled_margin, focus_margin, selected_margin)
    ambiguity_reasons: list[str] = []
    if disabled_margin < 0.22:
        ambiguity_reasons.append("enabled_disabled_margin_low")
    if focus_margin < 0.22:
        ambiguity_reasons.append("focus_margin_low")
    if category == "checkbox" and selected_margin < 0.22:
        ambiguity_reasons.append("selected_margin_low")
    if disabled and focused:
        ambiguity_reasons.append("disabled_and_focused_independently_supported")

    evidence = {
        "enabled": {
            "value": round(1.0 - disabled_score, 5),
            "threshold": round(1.0 - float(state_cfg["disabled_min_score"]), 5),
            "source": "complement_of_independent_disabled_channels",
            "channels": {
                "border_contrast": round(features.border_contrast, 4),
                "border_relative_to_scene": round(border_ratio, 5),
                "fill_distance_from_background": round(features.fill_distance_bg, 4),
                "fill_relative_to_scene": round(fill_ratio, 5),
            },
        },
        "disabled": {
            "value": round(disabled_score, 5),
            "threshold": round(float(state_cfg["disabled_min_score"]), 5),
            "source": "border_and_surface_fade_channels",
            "channels": {
                "local_grayscale_mean": round(features.interior_gray_mean, 4),
                "border_contrast": round(features.border_contrast, 4),
                "border_relative_to_scene": round(border_ratio, 5),
                "fill_distance_from_background": round(features.fill_distance_bg, 4),
                "fill_relative_to_scene": round(fill_ratio, 5),
                "ink_contrast_p95_p05": round(features.ink_contrast, 4),
            },
            "independent_from_focus": {
                "disabled_channels": [
                    "border_contrast",
                    "border_relative_to_scene",
                    "fill_distance_from_background",
                    "fill_relative_to_scene",
                ],
                "focus_channels_not_used": [
                    "border_highlight_band_px",
                    "outer_ring_accent_fraction",
                ],
            },
        },
        "selected": {
            "value": round(selected_score, 5),
            "threshold": round(float(state_cfg["selected_min_score"]), 5),
            "source": "central_marker_area_ratio" if category == "checkbox" else "not_applicable_static_non_checkbox",
            "channels": {
                "marker_area_ratio": round(features.mark_fraction, 5),
                "marker_bbox_normalized": [round(value, 4) for value in features.mark_bbox],
                "accent_area_ratio": round(features.accent_fraction, 5),
            },
        },
        "focused": {
            "value": round(focus_score, 5),
            "threshold": round(float(state_cfg["focus_min_score"]), 5),
            "source": "outer_highlight_ring_and_border_band",
            "channels": {
                "border_highlight_band_px": round(features.border_width_px, 3),
                "outer_ring_accent_fraction": round(features.outer_accent_fraction, 5),
                "outer_ring_contrast": round(features.outer_contrast, 4),
                "border_saturation": round(features.border_saturation, 5),
            },
            "independent_from_disabled": {
                "focus_channels": [
                    "border_highlight_band_px",
                    "outer_ring_accent_fraction",
                    "outer_ring_contrast",
                ],
                "disabled_channels_not_used": [
                    "border_relative_to_scene",
                    "fill_relative_to_scene",
                ],
            },
        },
    }
    return StateDecision(
        labels={
            "enabled": enabled,
            "disabled": disabled,
            "selected": selected,
            "focused": focused,
        },
        scores={
            "enabled": 1.0 - disabled_score,
            "disabled": disabled_score,
            "selected": selected_score,
            "focused": focus_score,
        },
        evidence=evidence,
        margin=margin,
        ambiguity_reasons=ambiguity_reasons,
    )
