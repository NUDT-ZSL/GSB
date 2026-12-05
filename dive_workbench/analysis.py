"""Clock estimation and source analysis used by the project builder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .constants import CAMERAS, SAMPLE_RATE
from .signal import (
    EventMatch,
    Pulse,
    detect_clap_pulses,
    fit_first_order,
    pair_events,
)
from .timebase import read_embedded_timecodes
from .utils import read_wav


@dataclass
class AnalysisResult:
    document: dict[str, Any]
    audio: dict[str, np.ndarray]
    pulses: dict[str, list[Pulse]]
    pair_matches: dict[str, list[EventMatch]]
    timecodes: dict[str, dict[str, Any]]


def _normalize_overrides(
    overrides: dict[str, dict[str, float]] | None,
) -> dict[str, dict[str, float]]:
    normalized: dict[str, dict[str, float]] = {}
    for camera, value in (overrides or {}).items():
        if camera not in CAMERAS:
            raise ValueError(f"Unknown camera {camera}")
        offset = float(value["offset_s"])
        rate = float(value["rate"])
        if not np.isfinite(offset) or not np.isfinite(rate) or rate <= 0.9 or rate >= 1.1:
            raise ValueError(f"Invalid clock override for {camera}: {value}")
        normalized[camera] = {
            "offset_s": offset,
            "rate": rate,
            "drift_ppm": (rate - 1.0) * 1e6,
        }
    return normalized


def _pair_is_adjacent(left: str, right: str) -> bool:
    return (left == "poolside" or right == "poolside")


def analyze_sources(
    manifest: dict[str, Any],
    data_root: Path,
    camera_overrides: dict[str, dict[str, float]] | None = None,
) -> AnalysisResult:
    overrides = _normalize_overrides(camera_overrides)
    audio: dict[str, np.ndarray] = {}
    pulses: dict[str, list[Pulse]] = {}
    for camera in manifest["cameras"]:
        samples, sample_rate = read_wav(
            data_root / manifest["cameras"][camera]["audio_path"]
        )
        if sample_rate != manifest["sample_rate"]:
            raise ValueError(f"Unexpected sample rate for {camera}")
        audio[camera] = samples
        pulses[camera] = detect_clap_pulses(samples, sample_rate)

    timecodes = read_embedded_timecodes(manifest, data_root)
    pair_matches: dict[str, list[EventMatch]] = {}
    pair_fits: dict[str, dict[str, Any]] = {}
    observed_pair_models: dict[str, dict[str, float]] = {}
    for left_index, left in enumerate(CAMERAS):
        for right in CAMERAS[left_index + 1 :]:
            pair_id = f"{left}__{right}"
            matches = pair_events(audio[left], audio[right], pulses[left], pulses[right], SAMPLE_RATE)
            pair_matches[pair_id] = matches
            fit = fit_first_order(
                np.array([event.camera_a_time_s for event in matches]),
                np.array([event.camera_b_time_s for event in matches]),
            )
            pair_fits[pair_id] = fit
            if fit["valid"]:
                observed_pair_models[pair_id] = {
                    "intercept_s": fit["intercept_s"],
                    "slope": fit["slope"],
                }

    reference = "poolside"
    camera_models: dict[str, dict[str, Any]] = {}
    if reference in overrides:
        reference_model = dict(overrides[reference])
        reference_model["source"] = "revision_override"
    else:
        reference_model = {
            "offset_s": 0.0,
            "rate": 1.0,
            "drift_ppm": 0.0,
            "source": "reference_anchor",
        }
    camera_models[reference] = reference_model

    for camera in CAMERAS:
        if camera == reference:
            continue
        if camera in overrides:
            camera_models[camera] = {
                **overrides[camera],
                "source": "revision_override",
            }
            continue
        pair_id = f"{reference}__{camera}"
        fit = pair_fits.get(pair_id)
        if not fit or not fit.get("valid"):
            raise ValueError(f"Cannot estimate clock model for {camera}")
        rate = reference_model["rate"] / fit["slope"]
        offset = reference_model["offset_s"] - fit["intercept_s"] * rate
        camera_models[camera] = {
            "offset_s": float(offset),
            "rate": float(rate),
            "drift_ppm": float((rate - 1.0) * 1e6),
            "source": "poolside_pair_fit",
        }

    pair_documents = []
    for left_index, left in enumerate(CAMERAS):
        for right in CAMERAS[left_index + 1 :]:
            pair_id = f"{left}__{right}"
            matches = pair_matches[pair_id]
            fit = pair_fits[pair_id]
            model_left = camera_models[left]
            model_right = camera_models[right]
            applied_slope = model_left["rate"] / model_right["rate"]
            applied_intercept = (
                model_left["offset_s"] - model_right["offset_s"]
            ) / model_right["rate"]
            residual_rows = []
            residuals = []
            for event in matches:
                prediction = applied_intercept + applied_slope * event.camera_a_time_s
                residual = event.camera_b_time_s - prediction
                residuals.append(residual)
                residual_rows.append(
                    {
                        "camera_a_local_s": float(event.camera_a_time_s),
                        "camera_b_local_s": float(event.camera_b_time_s),
                        "predicted_b_local_s": float(prediction),
                        "residual_ms": float(residual * 1e3),
                        "xcorr_coefficient": float(event.xcorr_coefficient),
                    }
                )
            residual_array = np.array(residuals, dtype=np.float64)
            confidence_a = [pulse.main_peak_confidence for pulse in pulses[left]]
            confidence_b = [pulse.main_peak_confidence for pulse in pulses[right]]
            echo_a = [
                pulse.echo_delay_s
                for pulse in pulses[left]
                if pulse.echo_delay_s > 0.012
            ]
            echo_b = [
                pulse.echo_delay_s
                for pulse in pulses[right]
                if pulse.echo_delay_s > 0.012
            ]
            pair_documents.append(
                {
                    "pair_id": pair_id,
                    "cameras": [left, right],
                    "adjacent_to_reference": _pair_is_adjacent(left, right),
                    "event_count": len(matches),
                    "applied": {
                        "local_b_intercept_s": float(applied_intercept),
                        "local_b_slope": float(applied_slope),
                        "drift_ppm": float((applied_slope - 1.0) * 1e6),
                    },
                    "observed_fit": fit,
                    "residual_table": residual_rows,
                    "residual_summary": {
                        "rms_ms": float(np.sqrt(np.mean(residual_array**2)) * 1e3)
                        if residual_array.size
                        else None,
                        "max_abs_ms": float(np.max(np.abs(residual_array)) * 1e3)
                        if residual_array.size
                        else None,
                    },
                    "main_peak_confidence": {
                        "camera_a_min": float(min(confidence_a)) if confidence_a else None,
                        "camera_a_mean": float(np.mean(confidence_a))
                        if confidence_a
                        else None,
                        "camera_b_min": float(min(confidence_b)) if confidence_b else None,
                        "camera_b_mean": float(np.mean(confidence_b))
                        if confidence_b
                        else None,
                        "echo_delay_camera_a_s": float(np.mean(echo_a)) if echo_a else None,
                        "echo_delay_camera_b_s": float(np.mean(echo_b)) if echo_b else None,
                        "pairing_xcorr_min": float(
                            min(event.xcorr_coefficient for event in matches)
                        )
                        if matches
                        else None,
                    },
                }
            )

    camera_documents = {}
    for camera in CAMERAS:
        pulse_list = pulses[camera]
        confidences = [pulse.main_peak_confidence for pulse in pulse_list]
        echo_delays = [
            pulse.echo_delay_s for pulse in pulse_list if pulse.echo_delay_s > 0.012
        ]
        tc = timecodes[camera]
        camera_documents[camera] = {
            **{
                key: value
                for key, value in camera_models[camera].items()
                if key != "source"
            },
            "estimate_source": camera_models[camera]["source"],
            "detected_pulse_count": len(pulse_list),
            "detected_pulse_local_s": [float(pulse.time_s) for pulse in pulse_list],
            "main_peak_confidence": {
                "minimum": float(min(confidences)) if confidences else None,
                "mean": float(np.mean(confidences)) if confidences else None,
                "echo_delay_mean_s": float(np.mean(echo_delays))
                if echo_delays
                else None,
            },
            "timecode_frame_count": tc["frame_count"],
            "timecode_last_local_s": float(tc["local_times_s"][-1]),
        }

    document = {
        "cameras": camera_documents,
        "pairs": pair_documents,
        "reference_camera": reference,
        "unified_time_anchor": "poolside.local",
        "sample_rate": SAMPLE_RATE,
        "pulse_pairing": {
            "method": "normalized waveform cross-correlation with main/echo peak confidence gate",
            "minimum_pulse_confidence": 0.15,
        },
        "camera_overrides": overrides,
    }
    return AnalysisResult(
        document=document,
        audio=audio,
        pulses=pulses,
        pair_matches=pair_matches,
        timecodes=timecodes,
    )


def pair_segment_estimates(
    analysis: AnalysisResult, segment_start_s: float, segment_end_s: float
) -> dict[str, Any]:
    """Fit pair drift parameters using events in a segment's local window."""

    output = {}
    margin = 0.35
    for pair in analysis.document["pairs"]:
        pair_id = pair["pair_id"]
        matches = analysis.pair_matches[pair_id]
        selected = [
            event
            for event in matches
            if segment_start_s - margin
            <= event.camera_a_time_s
            <= segment_end_s + margin
        ]
        fit = fit_first_order(
            np.array([event.camera_a_time_s for event in selected]),
            np.array([event.camera_b_time_s for event in selected]),
        )
        output[pair_id] = {
            "event_count": len(selected),
            "window_s": [segment_start_s - margin, segment_end_s + margin],
            "fitted_from_events": fit,
            "applied_global": pair["applied"],
            "residuals_ms": fit.get("residuals_ms", []),
        }
    return output
