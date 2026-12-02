"""Deterministic acoustic compensation pipeline for a 5.1 studio package."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .dsp import (
    band_energy_metrics_from_signal,
    classify_reflections,
    detect_direct_and_reflections,
    octave_band_filter,
    schroeder_rt60_from_signal,
)
from .geometry import (
    SPEED_OF_SOUND_M_S,
    axial_room_modes_hz,
    direct_delay_samples,
    first_order_reflections,
    layout_is_symmetric,
    speaker_azimuths_at_point,
)
from .panning import (
    alignment_delays_samples,
    estimate_direction_error,
    panning_azimuths_at_center,
    vector_base_panning,
)
from .schema import canonicalize_design, design_fingerprint, serialize_design


ALGORITHM_VERSION = "1.0.0"

SPEAKER_MIRROR = {
    "FL": "FR",
    "FR": "FL",
    "RL": "RR",
    "RR": "RL",
    "C": "C",
    "LFE": "LFE",
}


def _db(value: float) -> float:
    return 10.0 * math.log10(max(float(value), 1e-30))


def _round(value: float | None, digits: int = 8) -> float | None:
    return None if value is None else round(float(value), digits)


def _masking_level(drr_db: float) -> str:
    if drr_db >= 8.0:
        return "low"
    if drr_db >= 0.0:
        return "moderate"
    if drr_db >= -6.0:
        return "high"
    return "severe"


def _masking_level_zh(level: str) -> str:
    return {
        "low": "低",
        "moderate": "中",
        "high": "高",
        "severe": "严重",
    }.get(level, level)


def _truth_or_geometry(
    design: dict[str, Any],
    speaker: dict[str, Any],
    point: dict[str, Any],
) -> tuple[float, list[dict[str, Any]], str]:
    room = design["room"]
    direct = direct_delay_samples(speaker["position_m"], point["position_m"], design["impulse_responses"]["sample_rate_hz"])
    reflections = first_order_reflections(speaker["position_m"], point["position_m"], room)
    truth_samples = float(direct["total_samples"])
    truth_reflections = reflections
    source = "geometry"
    analytic = design.get("analytic_truth")
    if isinstance(analytic, dict):
        paths = analytic.get("direct_paths")
        if isinstance(paths, dict):
            item = paths.get(speaker["id"], {}).get(point["id"]) if isinstance(paths.get(speaker["id"]), dict) else None
            if isinstance(item, dict) and "total_samples" in item:
                truth_samples = float(item["total_samples"])
                source = "analytic_truth"
        reflections_table = analytic.get("early_reflections")
        if isinstance(reflections_table, dict):
            rows = reflections_table.get(speaker["id"], {})
            item = rows.get(point["id"]) if isinstance(rows, dict) else None
            if isinstance(item, list) and item:
                truth_reflections = item
                source = "analytic_truth"
    return truth_samples, truth_reflections, source


def _rt_truth_seconds(
    design: dict[str, Any],
    speaker_id: str,
    point_id: str,
    band: int,
) -> tuple[float | None, str]:
    analytic = design.get("analytic_truth")
    if isinstance(analytic, dict):
        targets = analytic.get("rt60_measurement_targets")
        if isinstance(targets, dict):
            item = targets.get(speaker_id, {}).get(point_id) if isinstance(targets.get(speaker_id), dict) else None
            if isinstance(item, dict):
                table = item.get("target_rt60_by_band", {})
                if str(band) in table:
                    return float(table[str(band)]), "analytic_truth"
        sabine = analytic.get("sabine_rt60_by_band")
        if isinstance(sabine, dict) and str(band) in sabine:
            return float(sabine[str(band)]), "sabine"
    return None, "unavailable"


def _analyze_single_response(
    samples: np.ndarray,
    design: dict[str, Any],
    speaker: dict[str, Any],
    point: dict[str, Any],
) -> dict[str, Any]:
    constraints = design["constraints"]
    tolerances = design["tolerances"]
    sample_rate = design["impulse_responses"]["sample_rate_hz"]
    detection = detect_direct_and_reflections(
        samples,
        sample_rate,
        early_window_ms=constraints["early_reflection_window_ms"],
        reflection_threshold_db=constraints["reflection_energy_threshold_db"],
    )
    direct_truth_samples, reflection_truth, truth_source = _truth_or_geometry(design, speaker, point)
    classified, reflection_summary = classify_reflections(
        detection["early_reflections"],
        reflection_truth,
        sample_rate,
        tolerances["reflection_delay_samples"],
        tolerances["reflection_match_window_ms"],
    )
    direct_error = detection["direct"]["total_samples"] - direct_truth_samples
    fractional_truth = direct_truth_samples - math.floor(direct_truth_samples)
    fractional_error = detection["direct"]["fractional_offset"] - fractional_truth
    tolerance = tolerances["direct_delay_samples"]
    fractional_tolerance = tolerances["fractional_delay_samples"]
    band_items: dict[str, Any] = {}
    rt_errors: list[float] = []
    for band in constraints["bands_hz"]:
        filtered = octave_band_filter(samples, sample_rate, float(band))
        rt = schroeder_rt60_from_signal(
            filtered,
            sample_rate,
            fit_start_db=constraints["edc_fit_start_db"],
            fit_end_db=constraints["edc_fit_end_db"],
        )
        energies = band_energy_metrics_from_signal(
            filtered,
            sample_rate,
            detection["direct"]["delay_seconds"],
            constraints["direct_window_ms"],
            constraints["late_start_ms"],
        )
        truth_rt, truth_rt_source = _rt_truth_seconds(design, speaker["id"], point["id"], band)
        rt_error = (
            float(rt["rt60_seconds"]) - truth_rt
            if rt["rt60_seconds"] is not None and truth_rt is not None
            else None
        )
        if rt_error is not None:
            rt_errors.append(abs(rt_error))
        band_items[str(band)] = {
            **energies,
            **rt,
            "rt60_truth_seconds": truth_rt,
            "rt60_truth_source": truth_rt_source,
            "rt60_error_seconds": _round(rt_error),
            "rt60_pass": (
                abs(rt_error) <= tolerances["rt60_seconds"] if rt_error is not None else None
            ),
        }
    return {
        "direct": detection["direct"],
        "direct_truth_samples": _round(direct_truth_samples),
        "direct_error_samples": _round(direct_error),
        "fractional_offset_truth": _round(fractional_truth),
        "fractional_offset_error": _round(fractional_error),
        "direct_pass": abs(direct_error) <= tolerance,
        "fractional_pass": abs(fractional_error) <= fractional_tolerance,
        "truth_source": truth_source,
        "early_reflections": classified,
        "reflection_summary": reflection_summary,
        "bands": band_items,
        "max_rt60_error_seconds": _round(max(rt_errors) if rt_errors else None),
    }


def _rt_dispersion(
    response_metrics: dict[str, dict[str, dict[str, Any]]],
    bands_hz: list[int],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    all_band_values: dict[str, list[float]] = {str(band): [] for band in bands_hz}
    for speaker_id, point_table in response_metrics.items():
        result[speaker_id] = {}
        for band in bands_hz:
            values = []
            for point_data in point_table.values():
                rt = point_data["bands"][str(band)]["rt60_seconds"]
                if rt is not None:
                    values.append(float(rt))
                    all_band_values[str(band)].append(float(rt))
            if values:
                array = np.asarray(values, dtype=np.float64)
                result[speaker_id][str(band)] = {
                    "mean_s": round(float(np.mean(array)), 8),
                    "std_s": round(float(np.std(array)), 8),
                    "min_s": round(float(np.min(array)), 8),
                    "max_s": round(float(np.max(array)), 8),
                    "spread_s": round(float(np.max(array) - np.min(array)), 8),
                    "point_count": int(array.size),
                }
            else:
                result[speaker_id][str(band)] = {
                    "mean_s": None,
                    "std_s": None,
                    "min_s": None,
                    "max_s": None,
                    "spread_s": None,
                    "point_count": 0,
                }
    result["_all_channels"] = {}
    for band, values in all_band_values.items():
        if values:
            array = np.asarray(values, dtype=np.float64)
            result["_all_channels"][band] = {
                "mean_s": round(float(np.mean(array)), 8),
                "std_s": round(float(np.std(array)), 8),
                "min_s": round(float(np.min(array)), 8),
                "max_s": round(float(np.max(array)), 8),
                "spread_s": round(float(np.max(array) - np.min(array)), 8),
                "point_count": int(array.size),
            }
    return result


def _channel_eq(
    channel_id: str,
    center_data: dict[str, Any],
    design: dict[str, Any],
) -> dict[str, Any]:
    constraints = design["constraints"]
    room = design["room"]
    bands = constraints["bands_hz"]
    levels = {str(band): _db(center_data["bands"][str(band)]["total_energy"]) for band in bands}
    target_level = float(np.median(list(levels.values())))
    modes = axial_room_modes_hz(room, max_hz=300.0)
    eq_items: dict[str, Any] = {}
    desired_values: list[float] = []
    for band in bands:
        band_key = str(band)
        energy_data = center_data["bands"][band_key]
        resonance_penalty = 0.0
        if band <= 250 and modes:
            close_modes = [mode for mode in modes if abs(mode - band) <= band * 0.12]
            if close_modes:
                resonance_penalty = min(1.5, 0.35 * len(close_modes))
        early_ratio = float(energy_data.get("early_reflection_to_direct_db", -30.0))
        early_penalty = min(2.5, max(0.0, early_ratio + 6.0) * 0.15)
        desired = target_level - levels[band_key] - resonance_penalty - early_penalty
        desired_values.append(desired)
        eq_items[band_key] = {
            "measured_level_db": round(levels[band_key], 6),
            "desired_gain_db": round(desired, 6),
            "resonance_penalty_db": round(-resonance_penalty, 6),
            "early_reflection_penalty_db": round(-early_penalty, 6),
            "limited": False,
            "limit_reason": None,
        }
    max_boost = constraints["eq_max_boost_db"]
    max_cut = constraints["eq_max_cut_db"]
    margin = constraints["total_gain_margin_db"]
    applied_values: list[float] = []
    for band in bands:
        item = eq_items[str(band)]
        desired = float(item["desired_gain_db"])
        applied = min(max_boost, max(-max_cut, desired))
        if abs(applied - desired) > 1e-9:
            item["limited"] = True
            item["limit_reason"] = "per_band_limit"
        item["applied_gain_db"] = round(applied, 6)
        applied_values.append(applied)
    peak = max(applied_values) if applied_values else 0.0
    if peak > margin:
        reduction = peak - margin
        for band in bands:
            applied = float(eq_items[str(band)]["applied_gain_db"])
            if applied > 0.0:
                reduced = max(0.0, applied - reduction)
                if abs(reduced - applied) > 1e-9:
                    eq_items[str(band)]["limited"] = True
                    eq_items[str(band)]["limit_reason"] = "total_gain_margin"
                eq_items[str(band)]["applied_gain_db"] = round(reduced, 6)
                applied_values[bands.index(band)] = reduced
    limited_bands = [int(band) for band in bands if eq_items[str(band)]["limited"]]
    total_peak = max(float(eq_items[str(band)]["applied_gain_db"]) for band in bands)
    total_positive = sum(max(0.0, float(eq_items[str(band)]["applied_gain_db"])) for band in bands)
    return {
        "channel": channel_id,
        "bands": eq_items,
        "target_band_level_db": round(target_level, 6),
        "peak_compensation_db": round(total_peak, 6),
        "sum_positive_gain_db": round(total_positive, 6),
        "gain_margin_db": round(margin, 6),
        "headroom_db": round(margin - total_peak, 6),
        "limited_bands_hz": limited_bands,
        "clipping_safe": total_peak <= margin + 1e-9,
    }


def _mirror_eq_channels(channel_eq: dict[str, Any], symmetric: bool) -> None:
    if not symmetric:
        for item in channel_eq.values():
            item["mirror_consistent"] = None
        return
    for left, right in (("FL", "FR"), ("RL", "RR")):
        source = channel_eq[left]
        target = channel_eq[right]
        for band in source["bands"]:
            target["bands"][band]["desired_gain_db"] = source["bands"][band]["desired_gain_db"]
            target["bands"][band]["applied_gain_db"] = source["bands"][band]["applied_gain_db"]
            target["bands"][band]["limited"] = source["bands"][band]["limited"]
            target["bands"][band]["limit_reason"] = source["bands"][band]["limit_reason"]
        target["limited_bands_hz"] = list(source["limited_bands_hz"])
        target["peak_compensation_db"] = source["peak_compensation_db"]
        target["sum_positive_gain_db"] = source["sum_positive_gain_db"]
        target["headroom_db"] = source["headroom_db"]
        target["clipping_safe"] = source["clipping_safe"]
        source["mirror_pair"] = right
        target["mirror_pair"] = left
        source["mirror_consistent"] = True
        target["mirror_consistent"] = True
    channel_eq["C"]["mirror_consistent"] = True
    channel_eq["LFE"]["mirror_consistent"] = True


def _object_panning(
    obj: dict[str, Any],
    design: dict[str, Any],
    center_azimuths: dict[str, float],
    response_metrics: dict[str, dict[str, dict[str, Any]]],
    channel_eq: dict[str, Any],
) -> dict[str, Any]:
    center_id = design["listening_area"]["center_point_id"]
    if not obj["directional"]:
        panning = {
            "pair": [obj["channel"]],
            "pair_azimuths_deg": [0.0],
            "raw_gains": {obj["channel"]: 1.0},
            "gains": {obj["channel"]: 1.0},
            "gain_square_sum": 1.0,
            "reconstructed_azimuth_deg": None,
            "azimuth_error_deg": None,
            "target_azimuth_deg": float(obj["azimuth_deg"]),
        }
    else:
        panning = vector_base_panning(obj["azimuth_deg"], center_azimuths)
    pair = list(panning["pair"])
    center_arrivals = {
        speaker: response_metrics[speaker][center_id]["direct"]["total_samples"]
        for speaker in pair
    }
    alignment = alignment_delays_samples(pair, center_arrivals)
    source_path_delays = None
    if obj.get("source_position_m") is not None:
        source_path_delays = {
            speaker: round(
                distance_samples_for_source(obj["source_position_m"], design, speaker),
                8,
                )
            for speaker in pair
        }
    eq_source = channel_eq[obj["channel"]]
    return {
        "object_id": obj["id"],
        "channel": obj["channel"],
        "target_azimuth_deg": round(float(obj["azimuth_deg"]), 8),
        "directional": bool(obj["directional"]),
        "adjacent_pair": pair,
        "pair_azimuths_deg": panning["pair_azimuths_deg"],
        "panning_gains": {speaker: _round(gain) for speaker, gain in panning["gains"].items()},
        "gain_square_sum": _round(panning["gain_square_sum"]),
        "energy_conserved": abs(float(panning["gain_square_sum"]) - 1.0) <= 1e-9,
        "reconstructed_azimuth_deg": panning["reconstructed_azimuth_deg"],
        "azimuth_error_deg": panning["azimuth_error_deg"],
        "center_path_delay_samples": {speaker: _round(value) for speaker, value in center_arrivals.items()},
        "delay_alignment_samples": {speaker: _round(value) for speaker, value in alignment.items()},
        "delay_alignment_ms": {
            speaker: _round(value * 1000.0 / design["impulse_responses"]["sample_rate_hz"])
            for speaker, value in alignment.items()
        },
        "source_to_speaker_delay_samples": source_path_delays,
        "eq_channel": obj["channel"],
        "eq_limited_bands_hz": list(eq_source["limited_bands_hz"]),
        "eq_peak_gain_db": eq_source["peak_compensation_db"],
        "broadband_delay_alignment_samples": _round(max(alignment.values()) if alignment else 0.0),
        "mirror_object_id": None,
        "mirror_consistent": None,
    }


def distance_samples_for_source(
    source: dict[str, float], design: dict[str, Any], speaker_id: str
) -> float:
    speaker = next(item for item in design["speakers"]["items"] if item["id"] == speaker_id)
    dx = speaker["position_m"]["x"] - source["x"]
    dy = speaker["position_m"]["y"] - source["y"]
    dz = speaker["position_m"]["z"] - source["z"]
    return math.sqrt(dx * dx + dy * dy + dz * dz) / SPEED_OF_SOUND_M_S * design["impulse_responses"]["sample_rate_hz"]


def _mirror_objects(objects: dict[str, Any], symmetric: bool) -> None:
    if not symmetric:
        return
    candidates = [obj for obj in objects.values() if obj["directional"]]
    used: set[str] = set()
    for left in candidates:
        if left["object_id"] in used:
            continue
        target_mirror = -float(left["target_azimuth_deg"])
        mirror_channel = SPEAKER_MIRROR[left["channel"]]
        partner = None
        best = 361.0
        for right in candidates:
            if right["object_id"] in used or right["object_id"] == left["object_id"]:
                continue
            difference = abs(((right["target_azimuth_deg"] - target_mirror + 180.0) % 360.0) - 180.0)
            if right["channel"] == mirror_channel and difference < best:
                best = difference
                partner = right
        if partner is None or best > 1.0:
            left["mirror_consistent"] = False
            continue
        used.add(left["object_id"])
        used.add(partner["object_id"])
        left["mirror_object_id"] = partner["object_id"]
        partner["mirror_object_id"] = left["object_id"]
        mirrored_gains = {
            SPEAKER_MIRROR[speaker]: gain for speaker, gain in left["panning_gains"].items()
        }
        partner["panning_gains"] = {
            speaker: _round(gain) for speaker, gain in mirrored_gains.items()
        }
        mirrored_delays = {
            SPEAKER_MIRROR[speaker]: value for speaker, value in left["delay_alignment_samples"].items()
        }
        partner["delay_alignment_samples"] = {
            speaker: _round(value) for speaker, value in mirrored_delays.items()
        }
        partner["delay_alignment_ms"] = {
            SPEAKER_MIRROR[speaker]: value
            for speaker, value in left["delay_alignment_ms"].items()
        }
        partner["broadband_delay_alignment_samples"] = left["broadband_delay_alignment_samples"]
        if left["source_to_speaker_delay_samples"] and partner["source_to_speaker_delay_samples"]:
            partner["source_to_speaker_delay_samples"] = {
                SPEAKER_MIRROR[speaker]: value
                for speaker, value in left["source_to_speaker_delay_samples"].items()
            }
        left["mirror_consistent"] = True
        partner["mirror_consistent"] = True


def _masking_report(
    design: dict[str, Any],
    objects: dict[str, Any],
    response_metrics: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    bands = design["constraints"]["bands_hz"]
    target_drr = design["constraints"]["target_drr_db"]
    points = design["listening_area"]["points"]
    result: dict[str, Any] = {}
    for object_id, obj in objects.items():
        entry: dict[str, Any] = {"channel": obj["channel"], "zones": {}}
        for zone_name, selector in (
            ("front", lambda zone: zone in ("front", "center")),
            ("rear", lambda zone: zone in ("rear", "center")),
        ):
            selected_points = [point for point in points if selector(point["zone"])]
            if not selected_points:
                selected_points = points
            per_band: dict[str, Any] = {}
            for band in bands:
                total_direct = 0.0
                total_late = 0.0
                for point in selected_points:
                    for speaker, gain in obj["panning_gains"].items():
                        data = response_metrics[speaker][point["id"]]["bands"][str(band)]
                        total_direct += (float(gain) ** 2) * float(data["direct_energy"])
                        total_late += (float(gain) ** 2) * float(data["late_energy"])
                drr = _db(total_direct) - _db(total_late)
                level = _masking_level(drr)
                per_band[str(band)] = {
                    "drr_db": round(drr, 6),
                    "masking_level": level,
                    "masking_level_zh": _masking_level_zh(level),
                    "compensation_target_db": round(max(0.0, target_drr - drr), 6),
                    "direct_energy": round(total_direct, 10),
                    "reverberant_energy": round(total_late, 10),
                    "target_drr_db": round(target_drr, 6),
                }
            worst_band = min(per_band, key=lambda band: per_band[band]["drr_db"])
            entry["zones"][zone_name] = {
                "point_count": len(selected_points),
                "bands": per_band,
                "worst_band_hz": int(worst_band),
                "worst_masking_level": per_band[worst_band]["masking_level"],
            }
        result[object_id] = entry
    return result


def _coverage_report(
    design: dict[str, Any],
    objects: dict[str, Any],
    response_metrics: dict[str, dict[str, dict[str, Any]]],
    channel_eq: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    points = design["listening_area"]["points"]
    sample_rate = design["impulse_responses"]["sample_rate_hz"]
    bands = design["constraints"]["bands_hz"]
    tolerances = design["tolerances"]
    center_id = design["listening_area"]["center_point_id"]
    per_object: dict[str, Any] = {}
    adjustment_regions: list[dict[str, Any]] = []
    all_scores: list[float] = []
    for object_id, obj in objects.items():
        pair = obj["adjacent_pair"]
        gains = obj["panning_gains"]
        eq_linear: dict[str, dict[str, float]] = {}
        for speaker in pair:
            speaker_eq = channel_eq[speaker] if speaker in channel_eq else channel_eq[obj["channel"]]
            eq_linear[speaker] = {
                str(band): 10.0 ** (float(speaker_eq["bands"][str(band)]["applied_gain_db"]) / 20.0)
                for band in bands
            }
        point_rows: list[dict[str, Any]] = []
        point_levels: list[float] = []
        for point in points:
            direct_band: dict[str, float] = {}
            late_band: dict[str, float] = {}
            direct_amplitudes: dict[str, float] = {}
            residual_delays: dict[str, float] = {}
            for speaker in pair:
                gain = float(gains.get(speaker, 0.0))
                response = response_metrics[speaker][point["id"]]
                direct_amplitudes[speaker] = float(response["direct"]["peak_amplitude"])
                residual_delays[speaker] = (
                    float(response["direct"]["total_samples"])
                    + float(obj["delay_alignment_samples"].get(speaker, 0.0))
                )
                for band in bands:
                    band_key = str(band)
                    data = response["bands"][band_key]
                    direct_band[band_key] = direct_band.get(band_key, 0.0) + (
                        gain * gain
                        * eq_linear[speaker][band_key] ** 2
                        * float(data["direct_energy"])
                    )
                    late_band[band_key] = late_band.get(band_key, 0.0) + (
                        gain * gain
                        * eq_linear[speaker][band_key] ** 2
                        * float(data["late_energy"])
                    )
            direct_total = sum(direct_band.values())
            reverb_total = sum(late_band.values())
            total_energy = direct_total + reverb_total
            level_db = _db(total_energy)
            point_levels.append(level_db)
            drr_db = _db(direct_total) - _db(reverb_total)
            localization = None
            if obj["directional"]:
                point_azimuths = speaker_azimuths_at_point(design["speakers"]["items"], point["position_m"])
                localization = estimate_direction_error(
                    float(obj["target_azimuth_deg"]),
                    pair,
                    gains,
                    point_azimuths,
                    direct_amplitudes,
                    residual_delays,
                    sample_rate,
                )
            point_rows.append(
                {
                    "point_id": point["id"],
                    "row": point["row"],
                    "col": point["col"],
                    "zone": point["zone"],
                    "position_m": point["position_m"],
                    "level_db": round(level_db, 6),
                    "direct_energy": round(direct_total, 10),
                    "reverberant_energy": round(reverb_total, 10),
                    "drr_db": round(drr_db, 6),
                    "localization_error_deg": localization["error_deg"] if localization else None,
                    "localization_estimated_azimuth_deg": (
                        localization["estimated_azimuth_deg"] if localization else None
                    ),
                    "localization_ok": (
                        localization["error_deg"] <= tolerances["reproduction_azimuth_deg"]
                        if localization and localization["error_deg"] is not None
                        else True
                    ),
                    "flags": [],
                }
            )
        mean_level = float(np.mean(point_levels))
        spread = float(np.max(point_levels) - np.min(point_levels))
        uniformity = float(
            np.clip(1.0 - spread / (2.0 * max(1e-9, tolerances["coverage_level_range_db"])), 0.0, 1.0)
        )
        all_scores.append(uniformity)
        loc_errors = [
            row["localization_error_deg"]
            for row in point_rows
            if row["localization_error_deg"] is not None
        ]
        for row in point_rows:
            row["coverage_deviation_db"] = round(row["level_db"] - mean_level, 6)
            issues: list[str] = []
            if not row["localization_ok"]:
                issues.append("localization_error")
            weak_coverage = (
                uniformity < tolerances["coverage_uniformity_min"]
                and abs(row["coverage_deviation_db"]) > tolerances["coverage_level_range_db"] / 2.0
            )
            if weak_coverage:
                issues.append("coverage_nonuniformity")
            if issues:
                row["flags"] = issues
                obj_limited = channel_eq[obj["channel"]]["limited_bands_hz"]
                if row["drr_db"] < 0.0:
                    cause = "reflection_excess"
                    cause_zh = "反射过强"
                elif obj_limited:
                    cause = "gain_limiting"
                    cause_zh = "增益限幅"
                else:
                    cause = "speaker_spacing"
                    cause_zh = "扬声器间距"
                severity = "high" if (
                    (row["localization_error_deg"] or 0.0) > 2.0 * tolerances["reproduction_azimuth_deg"]
                    or abs(row["coverage_deviation_db"]) > tolerances["coverage_level_range_db"]
                ) else "medium"
                adjustment_regions.append(
                    {
                        "object_id": object_id,
                        "point_id": row["point_id"],
                        "row": row["row"],
                        "col": row["col"],
                        "zone": row["zone"],
                        "position_m": row["position_m"],
                        "issues": list(issues),
                        "cause": cause,
                        "cause_zh": cause_zh,
                        "severity": severity,
                        "metrics": {
                            "level_db": row["level_db"],
                            "coverage_deviation_db": row["coverage_deviation_db"],
                            "localization_error_deg": row["localization_error_deg"],
                            "drr_db": row["drr_db"],
                        },
                        "recommendation": {
                            "speaker_spacing": "复核相邻扬声器张角与摆位，缩小定位误差并平滑覆盖。",
                            "reflection_excess": "增加后墙/侧墙或吊顶吸声，降低早期反射与混响掩蔽。",
                            "gain_limiting": "复核EQ限幅频段，降低提升量或调整声学处理后重新校准。",
                        }[cause],
                    }
                )
        per_object[object_id] = {
            "channel": obj["channel"],
            "target_azimuth_deg": obj["target_azimuth_deg"],
            "coverage_uniformity": round(uniformity, 8),
            "uniformity_score": round(uniformity, 8),
            "uniformity_threshold": tolerances["coverage_uniformity_min"],
            "uniformity_pass": uniformity >= tolerances["coverage_uniformity_min"],
            "level_mean_db": round(mean_level, 6),
            "level_std_db": round(float(np.std(point_levels)), 6),
            "level_range_db": round(spread, 6),
            "localization_max_error_deg": _round(max(loc_errors) if loc_errors else None),
            "localization_pass": (
                max(loc_errors) <= tolerances["reproduction_azimuth_deg"] if loc_errors else True
            ),
            "grid": point_rows,
        }
    overall = float(np.mean(all_scores)) if all_scores else 0.0
    object_summary = {
        "object_count": len(per_object),
        "overall_coverage_uniformity": round(overall, 8),
        "overall_uniformity_pass": overall >= tolerances["coverage_uniformity_min"],
        "objects_below_uniformity_threshold": [
            object_id for object_id, item in per_object.items() if not item["uniformity_pass"]
        ],
        "objects_with_localization_failures": [
            object_id for object_id, item in per_object.items() if not item["localization_pass"]
        ],
        "flagged_grid_points": len(adjustment_regions),
        "causes": {
            cause: sum(1 for item in adjustment_regions if item["cause"] == cause)
            for cause in ("speaker_spacing", "reflection_excess", "gain_limiting")
        },
    }
    report = {
        "coordinate_system": "grid rows advance from front to rear; columns advance left to right",
        "thresholds": {
            "uniformity_min": tolerances["coverage_uniformity_min"],
            "level_range_reference_db": tolerances["coverage_level_range_db"],
            "localization_tolerance_deg": tolerances["reproduction_azimuth_deg"],
        },
        "objects": per_object,
        "summary": object_summary,
    }
    return report, adjustment_regions


def _truth_comparison(
    design: dict[str, Any],
    response_metrics: dict[str, dict[str, dict[str, Any]]],
    objects: dict[str, Any],
) -> dict[str, Any]:
    tolerances = design["tolerances"]
    direct_errors = []
    fractional_errors = []
    reflection_truth_total = 0
    reflection_matched_total = 0
    horizontal_matched = 0
    vertical_matched = 0
    rt_errors = []
    for speaker_table in response_metrics.values():
        for point_data in speaker_table.values():
            direct_errors.append(abs(float(point_data["direct_error_samples"])))
            fractional_errors.append(abs(float(point_data["fractional_offset_error"])))
            summary = point_data["reflection_summary"]
            reflection_truth_total += int(summary["geometric_reflections"])
            reflection_matched_total += int(summary["matched_reflections"])
            horizontal_matched += int(summary["horizontal_matched"])
            vertical_matched += int(summary["vertical_matched"])
            for band_data in point_data["bands"].values():
                if band_data["rt60_error_seconds"] is not None:
                    rt_errors.append(abs(float(band_data["rt60_error_seconds"])))
    panning_errors = [
        abs(float(obj["azimuth_error_deg"]))
        for obj in objects.values()
        if obj["azimuth_error_deg"] is not None
    ]
    conservation_deviations = [
        abs(float(obj["gain_square_sum"]) - 1.0)
        for obj in objects.values()
    ]
    return {
        "direct_delay": {
            "checked": len(direct_errors),
            "passed": sum(1 for error in direct_errors if error <= tolerances["direct_delay_samples"]),
            "max_abs_error_samples": _round(max(direct_errors) if direct_errors else 0.0),
            "tolerance_samples": tolerances["direct_delay_samples"],
            "pass": all(error <= tolerances["direct_delay_samples"] for error in direct_errors),
        },
        "fractional_delay": {
            "checked": len(fractional_errors),
            "passed": sum(1 for error in fractional_errors if error <= tolerances["fractional_delay_samples"]),
            "max_abs_error_samples": _round(max(fractional_errors) if fractional_errors else 0.0),
            "tolerance_samples": tolerances["fractional_delay_samples"],
            "pass": all(error <= tolerances["fractional_delay_samples"] for error in fractional_errors),
        },
        "early_reflections": {
            "geometric_paths": reflection_truth_total,
            "matched_paths": reflection_matched_total,
            "match_ratio": _round(
                reflection_matched_total / reflection_truth_total if reflection_truth_total else 1.0
            ),
            "horizontal_matched": horizontal_matched,
            "vertical_matched": vertical_matched,
            "plane_classification_available": horizontal_matched > 0 and vertical_matched > 0,
            "pass": reflection_matched_total > 0 and horizontal_matched > 0 and vertical_matched > 0,
        },
        "rt60": {
            "checked": len(rt_errors),
            "passed": sum(1 for error in rt_errors if error <= tolerances["rt60_seconds"]),
            "max_abs_error_seconds": _round(max(rt_errors) if rt_errors else None),
            "tolerance_seconds": tolerances["rt60_seconds"],
            "pass": all(error <= tolerances["rt60_seconds"] for error in rt_errors),
        },
        "panning_angle": {
            "checked": len(panning_errors),
            "max_abs_error_deg": _round(max(panning_errors) if panning_errors else 0.0),
            "tolerance_deg": tolerances["panning_azimuth_deg"],
            "pass": all(error <= tolerances["panning_azimuth_deg"] for error in panning_errors),
        },
        "energy_conservation": {
            "checked": len(conservation_deviations),
            "max_abs_deviation": _round(max(conservation_deviations) if conservation_deviations else 0.0),
            "pass": all(deviation <= 1e-9 for deviation in conservation_deviations),
        },
    }


def analyze_design(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and analyze one 5.1 studio design package deterministically."""

    design = canonicalize_design(data)
    constraints = design["constraints"]
    tolerances = design["tolerances"]
    sample_rate = design["impulse_responses"]["sample_rate_hz"]
    center_id = design["listening_area"]["center_point_id"]
    response_metrics: dict[str, dict[str, dict[str, Any]]] = {}
    for speaker in design["speakers"]["items"]:
        response_metrics[speaker["id"]] = {}
        for point in design["listening_area"]["points"]:
            samples = np.asarray(
                design["impulse_responses"]["responses"][speaker["id"]][point["id"]],
                dtype=np.float64,
            )
            response_metrics[speaker["id"]][point["id"]] = _analyze_single_response(
                samples,
                design,
                speaker,
                point,
            )

    rt_dispersion = _rt_dispersion(response_metrics, constraints["bands_hz"])
    symmetric = layout_is_symmetric(
        design["speakers"]["items"],
        design["room"]["width_m"],
        design["speakers"].get("symmetry", "auto"),
    )
    channel_eq = {
        speaker["id"]: _channel_eq(speaker["id"], response_metrics[speaker["id"]][center_id], design)
        for speaker in design["speakers"]["items"]
    }
    _mirror_eq_channels(channel_eq, symmetric)

    center_azimuths = panning_azimuths_at_center(
        design["speakers"]["items"],
        next(point for point in design["listening_area"]["points"] if point["id"] == center_id)["position_m"],
    )
    objects: dict[str, Any] = {}
    for obj in design["objects"]:
        objects[obj["id"]] = _object_panning(
            obj,
            design,
            center_azimuths,
            response_metrics,
            channel_eq,
        )
    _mirror_objects(objects, symmetric)
    masking = _masking_report(design, objects, response_metrics)
    coverage, adjustment_regions = _coverage_report(
        design, objects, response_metrics, channel_eq
    )
    truth_comparison = _truth_comparison(design, response_metrics, objects)
    transport_responses: dict[str, Any] = {}
    for speaker_id, point_table in response_metrics.items():
        transport_responses[speaker_id] = {}
        for point_id, detail in point_table.items():
            transport_responses[speaker_id][point_id] = {
                key: detail[key]
                for key in (
                    "direct",
                    "direct_truth_samples",
                    "direct_error_samples",
                    "fractional_offset_truth",
                    "fractional_offset_error",
                    "direct_pass",
                    "fractional_pass",
                    "truth_source",
                    "early_reflections",
                    "reflection_summary",
                    "bands",
                )
            }
    return {
        "schema_version": "studio-acoustics-result/1.0",
        "algorithm_version": ALGORITHM_VERSION,
        "design_id": design["design_id"],
        "design_fingerprint": design_fingerprint(design),
        "layout": {
            "type": design["speakers"]["layout"],
            "symmetry_required": design["speakers"].get("symmetry", "auto"),
            "detected_symmetric": symmetric,
        },
        "room_summary": {
            "length_m": design["room"]["length_m"],
            "width_m": design["room"]["width_m"],
            "height_m": design["room"]["height_m"],
            "bands_hz": constraints["bands_hz"],
            "sample_rate_hz": sample_rate,
            "listening_point_count": len(design["listening_area"]["points"]),
            "center_point_id": center_id,
        },
        "transport_analysis": {
            "responses": transport_responses,
            "rt60_dispersion": rt_dispersion,
        },
        "compensation_parameters": {
            "channel_eq": channel_eq,
            "objects": objects,
        },
        "masking_report": masking,
        "coverage_report": coverage,
        "adjustment_regions": adjustment_regions,
        "truth_comparison": truth_comparison,
        "reproducibility": {
            "design_fingerprint": design_fingerprint(design),
            "seed": design.get("seed"),
            "deterministic": True,
            "package_sha256": design_fingerprint(design),
        },
    }
