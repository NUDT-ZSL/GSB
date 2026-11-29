"""Paired note comparison, tolerance decisions, and attribution."""

from __future__ import annotations

import math
from typing import Any


def _abs_or_zero(value: float | None) -> float:
    return abs(float(value)) if value is not None else 0.0


def _delta(after: float | None, before: float | None) -> float | None:
    if after is None or before is None:
        return None
    value = float(after) - float(before)
    return value if math.isfinite(value) else None


def _harmonic_map(features: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        int(item["harmonic"]): item
        for item in features["harmonic_energy_distribution"]
    }


def _decay_map(features: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {
        int(item["harmonic"]): item
        for item in features["decay_constants"]["harmonics"]
    }


def _group_harmonic_ranges(
    harmonic_rows: list[dict[str, Any]], significant_key: str
) -> list[dict[str, Any]]:
    significant = [
        row for row in harmonic_rows if bool(row.get(significant_key))
    ]
    if not significant:
        return []
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for row in significant:
        if current and int(row["harmonic"]) > int(current[-1]["harmonic"]) + 1:
            groups.append(current)
            current = []
        current.append(row)
    if current:
        groups.append(current)
    ranges: list[dict[str, Any]] = []
    for group in groups:
        ranges.append(
            {
                "harmonic_range": [
                    int(group[0]["harmonic"]),
                    int(group[-1]["harmonic"]),
                ],
                "frequency_hz": [
                    min(
                        float(item["before_frequency_hz"])
                        for item in group
                        if item["before_frequency_hz"] is not None
                    ),
                    max(
                        float(item["after_frequency_hz"])
                        for item in group
                        if item["after_frequency_hz"] is not None
                    ),
                ],
            }
        )
    return ranges


def compare_pair(
    pair: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    tolerances: dict[str, Any],
) -> dict[str, Any]:
    """Compare one before/after pair using harmonic-index alignment."""
    before_harmonics = _harmonic_map(before)
    after_harmonics = _harmonic_map(after)
    before_decay = _decay_map(before)
    after_decay = _decay_map(after)
    harmonic_differences: list[dict[str, Any]] = []
    for harmonic in sorted(set(before_harmonics) | set(after_harmonics)):
        before_row = before_harmonics.get(harmonic)
        after_row = after_harmonics.get(harmonic)
        energy_delta = _delta(
            after_row.get("energy_relative_db") if after_row else None,
            before_row.get("energy_relative_db") if before_row else None,
        )
        before_decay_row = before_decay.get(harmonic)
        after_decay_row = after_decay.get(harmonic)
        tau_before = (
            before_decay_row.get("decay_time_constant_s")
            if before_decay_row
            else None
        )
        tau_after = (
            after_decay_row.get("decay_time_constant_s")
            if after_decay_row
            else None
        )
        tau_delta = _delta(tau_after, tau_before)
        tau_threshold = None
        if tau_before is not None:
            tau_threshold = max(
                float(tolerances["decay_absolute_s"]),
                abs(float(tau_before)) * float(tolerances["decay_relative"]),
            )
        harmonic_differences.append(
            {
                "harmonic": harmonic,
                "before_frequency_hz": (
                    before_row.get("frequency_hz") if before_row else None
                ),
                "after_frequency_hz": (
                    after_row.get("frequency_hz") if after_row else None
                ),
                "frequency_shift_hz": _delta(
                    after_row.get("frequency_hz") if after_row else None,
                    before_row.get("frequency_hz") if before_row else None,
                ),
                "energy_delta_db": energy_delta,
                "energy_significant": bool(
                    energy_delta is not None
                    and abs(energy_delta) >= float(tolerances["harmonic_energy_db"])
                ),
                "before_decay_tau_s": tau_before,
                "after_decay_tau_s": tau_after,
                "decay_tau_delta_s": tau_delta,
                "decay_tau_threshold_s": tau_threshold,
                "decay_significant": bool(
                    tau_delta is not None
                    and tau_threshold is not None
                    and abs(tau_delta) >= tau_threshold
                ),
                "before_decay_valid": bool(
                    before_decay_row and before_decay_row.get("valid")
                ),
                "after_decay_valid": bool(
                    after_decay_row and after_decay_row.get("valid")
                ),
            }
        )

    onset_slope_diff = _delta(
        after.get("onset_slope_db_per_s"), before.get("onset_slope_db_per_s")
    )
    onset_centroid_diff = _delta(
        after.get("transient_centroid_ms"), before.get("transient_centroid_ms")
    )
    onset_slope_significant = bool(
        onset_slope_diff is not None
        and abs(onset_slope_diff) >= float(tolerances["onset_slope_db_per_s"])
    )
    onset_centroid_significant = bool(
        onset_centroid_diff is not None
        and abs(onset_centroid_diff) >= float(tolerances["onset_centroid_ms"])
    )

    bow_noise_diff = _delta(
        after.get("bow_noise_ratio_db"), before.get("bow_noise_ratio_db")
    )
    bow_noise_significant = bool(
        bow_noise_diff is not None
        and abs(bow_noise_diff) >= float(tolerances["bow_noise_ratio_db"])
    )
    body_energy_diff = _delta(
        after.get("body_resonance_energy_ratio_db"),
        before.get("body_resonance_energy_ratio_db"),
    )
    body_energy_significant = bool(
        body_energy_diff is not None
        and abs(body_energy_diff) >= float(tolerances["body_energy_db"])
    )

    before_peak = before.get("resonance_peak_hz")
    after_peak = after.get("resonance_peak_hz")
    resonance_peak_shift = _delta(after_peak, before_peak)
    resonance_peak_significant = bool(
        resonance_peak_shift is not None
        and abs(resonance_peak_shift) >= float(tolerances["resonance_peak_hz"])
    )
    centroid_shift = _delta(
        after.get("resonance_centroid_hz"), before.get("resonance_centroid_hz")
    )
    body_peak_band_energy_diff = _delta(
        after.get("resonance_peak_band_energy_ratio_db"),
        before.get("resonance_peak_band_energy_ratio_db"),
    )
    body_peak_band_energy_significant = bool(
        body_peak_band_energy_diff is not None
        and abs(body_peak_band_energy_diff)
        >= float(tolerances["body_energy_db"])
    )

    energy_ranges = _group_harmonic_ranges(harmonic_differences, "energy_significant")
    decay_ranges = _group_harmonic_ranges(harmonic_differences, "decay_significant")
    significant_harmonics = [
        row["harmonic"]
        for row in harmonic_differences
        if row["energy_significant"] or row["decay_significant"]
    ]

    body_changed = bool(
        resonance_peak_significant
        and (body_energy_significant or body_peak_band_energy_significant)
    )
    bow_changed = bool(
        (
            onset_slope_significant
            and onset_centroid_significant
            and bow_noise_diff is not None
            and bow_noise_diff > 0.25 * float(tolerances["bow_noise_ratio_db"])
        )
        or bow_noise_significant
    )
    significant = bool(
        bow_changed or body_changed or significant_harmonics
    )

    significant_regions: list[str] = []
    if onset_slope_significant or onset_centroid_significant:
        significant_regions.append("attack")
    if bow_noise_significant:
        significant_regions.append("bow_noise_band")
    if body_changed:
        significant_regions.append("body_resonance_band")
    for item in energy_ranges:
        low, high = item["harmonic_range"]
        significant_regions.append(f"harmonic_energy_{low}-{high}")
    for item in decay_ranges:
        low, high = item["harmonic_range"]
        significant_regions.append(f"decay_{low}-{high}")

    labels: list[str] = []
    if bow_changed:
        labels.append("bow")
    if body_changed:
        labels.append("body")
    if significant and not labels:
        labels.append("unclassified")
    if not significant:
        labels.append("none")

    slope_strength = (
        _abs_or_zero(onset_slope_diff) / float(tolerances["onset_slope_db_per_s"])
        if tolerances["onset_slope_db_per_s"] > 0
        else 0.0
    )
    bow_noise_strength = (
        _abs_or_zero(bow_noise_diff) / float(tolerances["bow_noise_ratio_db"])
        if tolerances["bow_noise_ratio_db"] > 0
        else 0.0
    )
    bow_confidence = (
        min(1.0, max(slope_strength, bow_noise_strength)) if bow_changed else 0.0
    )
    if body_changed:
        peak_strength = min(
            1.0,
            _abs_or_zero(resonance_peak_shift)
            / max(float(tolerances["resonance_peak_hz"]), 1e-9),
        )
        body_energy_strength = min(
            1.0,
            _abs_or_zero(body_energy_diff)
            / max(float(tolerances["body_energy_db"]), 1e-9),
        )
        peak_band_strength = min(
            1.0,
            _abs_or_zero(body_peak_band_energy_diff)
            / max(float(tolerances["body_energy_db"]), 1e-9),
        )
        body_confidence = min(
            peak_strength, max(body_energy_strength, peak_band_strength)
        )
    else:
        body_confidence = 0.0
    confidence = max(bow_confidence, body_confidence)

    review_items: list[str] = []
    if body_changed and bow_changed:
        review_items.append("弓法与琴体同时变化，建议使用控制弓法复录后再次分解")
    elif body_changed:
        review_items.append("建议检查琴体共振峰、琴码/音孔或共鸣箱工艺变化")
    elif bow_changed:
        review_items.append("建议核对弓压、弓速、触弦点及弓毛松香状态")
    unresolved_body = bool(
        (body_energy_significant and not resonance_peak_significant)
        or (resonance_peak_significant and not body_energy_significant)
    )
    if unresolved_body:
        review_items.append("琴体频段能量与共振峰轨迹证据不一致，建议复测")
    fit_outliers = sorted(
        set(
            before.get("decay_constants", {}).get(
                "residual_over_limit_harmonics", []
            )
        )
        | set(
            after.get("decay_constants", {}).get(
                "residual_over_limit_harmonics", []
            )
        )
    )
    if fit_outliers:
        review_items.append(
            "衰减拟合残差超限谐波: "
            + ",".join(str(value) for value in fit_outliers)
        )

    return {
        "pair_id": pair["pair_id"],
        "before_note_id": pair["before_note_id"],
        "after_note_id": pair["after_note_id"],
        "instrument": before["instrument"],
        "performer": before["performer"],
        "pitch_hz": before["pitch_hz"],
        "significant": significant,
        "significant_regions": significant_regions,
        "significant_harmonics": significant_harmonics,
        "significant_harmonic_energy_ranges": energy_ranges,
        "significant_decay_ranges": decay_ranges,
        "onset_slope_delta_db_per_s": onset_slope_diff,
        "onset_slope_significant": onset_slope_significant,
        "transient_centroid_delta_ms": onset_centroid_diff,
        "transient_centroid_significant": onset_centroid_significant,
        "harmonic_energy_deltas": harmonic_differences,
        "bow_noise_ratio_delta_db": bow_noise_diff,
        "bow_noise_ratio_significant": bow_noise_significant,
        "body_resonance_energy_delta_db": body_energy_diff,
        "body_resonance_energy_significant": body_energy_significant,
        "resonance_peak_band_energy_delta_db": body_peak_band_energy_diff,
        "resonance_peak_band_energy_significant": body_peak_band_energy_significant,
        "resonance_peak_before_hz": before_peak,
        "resonance_peak_after_hz": after_peak,
        "resonance_peak_shift_hz": resonance_peak_shift,
        "resonance_peak_significant": resonance_peak_significant,
        "resonance_centroid_shift_hz": centroid_shift,
        "tolerances": {
            "onset_slope_db_per_s": float(tolerances["onset_slope_db_per_s"]),
            "onset_centroid_ms": float(tolerances["onset_centroid_ms"]),
            "harmonic_energy_db": float(tolerances["harmonic_energy_db"]),
            "decay_relative": float(tolerances["decay_relative"]),
            "decay_absolute_s": float(tolerances["decay_absolute_s"]),
            "resonance_peak_hz": float(tolerances["resonance_peak_hz"]),
            "body_energy_db": float(tolerances["body_energy_db"]),
            "bow_noise_ratio_db": float(tolerances["bow_noise_ratio_db"]),
        },
        "attribution": {
            "labels": labels,
            "primary": (
                "bow+body"
                if bow_changed and body_changed
                else "bow"
                if bow_changed
                else "body"
                if body_changed
                else labels[0]
            ),
            "bow_related": bow_changed,
            "body_related": body_changed,
            "bow_confidence": float(bow_confidence),
            "body_confidence": float(body_confidence),
            "confidence": float(confidence),
            "evidence": {
                "onset_slope": onset_slope_significant,
                "transient_centroid": onset_centroid_significant,
                "bow_noise_ratio": bow_noise_significant,
                "resonance_peak_shift": resonance_peak_significant,
                "body_band_energy": body_energy_significant,
                "resonance_peak_band_energy": body_peak_band_energy_significant,
            },
        },
        "review_items": review_items,
    }
