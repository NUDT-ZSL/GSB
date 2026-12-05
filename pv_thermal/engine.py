from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

import numpy as np

from .config import AnalysisConfig
from .flatfield import fit_and_flatfield
from .shadows import detect_shadow_band
from .statistics import build_review_items, sort_review_items, temperature_metrics
from .types import ComponentResult, FrameResult, FrameTruth, SequenceBundle


def _round_mk(values: np.ndarray) -> np.ndarray:
    return np.rint(np.asarray(values, dtype=np.float64)).astype(np.int32)


def _safe_mean(stack: list[np.ndarray], shape: tuple[int, int]) -> np.ndarray:
    if not stack:
        return np.zeros(shape, dtype=np.int32)
    return _round_mk(np.mean(np.stack(stack, axis=0), axis=0))


class InspectionEngine:
    def __init__(self, config: AnalysisConfig | None = None) -> None:
        self.config = config or AnalysisConfig()

    def analyze_frame(
        self,
        truth: FrameTruth,
        *,
        power_low: bool,
        gain_adjustment: float = 1.0,
    ) -> FrameResult:
        corrected_float_mk, background_mk, gain_field, params, fallback = fit_and_flatfield(
            truth.raw_mk,
            self.config,
            gain_peak_reference=truth.vignette_peak_truth,
            gain_adjustment=gain_adjustment,
        )
        corrected_mk = _round_mk(corrected_float_mk)
        height, width = corrected_mk.shape
        shadow_mask, shadow_polygon, drop_c, direction_deg, profile, diagnostics = detect_shadow_band(
            corrected_mk,
            self.config,
            power_low=power_low,
        )
        if shadow_mask.shape != (height, width):
            shadow_mask = np.zeros((height, width), dtype=np.bool_)
        deshadowed_float = corrected_float_mk.copy()
        if shadow_mask.any() and drop_c > 0.0:
            # Subtract the attenuation deficit by restoring the dropped
            # temperature inside the shadow band.
            deshadowed_float[shadow_mask] += drop_c * 1000.0
        deshadowed_mk = _round_mk(deshadowed_float)

        annotation_pixels = int(truth.shadow_annotation.sum())
        if annotation_pixels > 0:
            hit_rate = float(np.count_nonzero(shadow_mask & truth.shadow_annotation)) / annotation_pixels
        else:
            hit_rate = 1.0 if not shadow_mask.any() else 0.0

        return FrameResult(
            truth=truth,
            background_mk=np.asarray(background_mk, dtype=np.float32),
            gain_field=np.asarray(gain_field, dtype=np.float32),
            correction_params=params,
            fit_fallback=bool(fallback),
            corrected_mk=corrected_mk,
            shadow_mask=shadow_mask,
            shadow_polygon=shadow_polygon,
            shadow_drop_est_c=float(drop_c),
            shadow_direction_deg=float(direction_deg),
            shadow_profile=np.asarray(profile, dtype=np.float32),
            shadow_diagnostics=diagnostics,
            deshadowed_mk=deshadowed_mk,
            shadow_hit_rate=float(hit_rate),
            power_low=bool(power_low),
            zero_frame=bool(truth.zero_frame),
        )

    def analyze_component(
        self,
        frames: Iterable[FrameTruth],
        *,
        gain_adjustment: float = 1.0,
    ) -> ComponentResult:
        frame_list = sorted(list(frames), key=lambda frame: frame.frame_index)
        if not frame_list:
            raise ValueError("component has no frames")
        powers = np.asarray([frame.power_kw for frame in frame_list], dtype=np.float64)
        power_reference = float(np.median(powers))
        component_id = frame_list[0].component_id
        results: list[FrameResult] = []
        for frame in frame_list:
            results.append(
                self.analyze_frame(
                    frame,
                    power_low=bool(frame.power_kw <= power_reference),
                    gain_adjustment=gain_adjustment,
                    )
            )

        shape = results[0].corrected_mk.shape
        valid_corrected = [result.corrected_mk for result in results if not result.zero_frame]
        valid_deshadowed = [result.deshadowed_mk for result in results if not result.zero_frame]
        if not valid_corrected:
            valid_corrected = [np.zeros(shape, dtype=np.int32)]
            valid_deshadowed = [np.zeros(shape, dtype=np.int32)]
        corrected_mean = _safe_mean(valid_corrected, shape)
        deshadowed_mean = _safe_mean(valid_deshadowed, shape)
        metrics = temperature_metrics(deshadowed_mean, self.config)

        review_items = build_review_items(
            component_id,
            deshadowed_mean,
            metrics,
            config=self.config,
            fallback_frames=sum(1 for item in results if item.fit_fallback),
        )

        shadow_summaries: list[dict[str, Any]] = []
        for result in results:
            shadow_summaries.append(
                {
                    "component_id": component_id,
                    "frame_index": int(result.truth.frame_index),
                    "power_kw": float(result.truth.power_kw),
                    "power_low": bool(result.power_low),
                    "mean_c": float(np.mean(result.corrected_mk) / 1000.0),
                    "estimated_pixels": int(result.shadow_mask.sum()),
                    "annotated_pixels": int(result.truth.shadow_annotation.sum()),
                    "hit_rate": float(result.shadow_hit_rate),
                    "drop_c": float(result.shadow_drop_est_c),
                    "direction_deg": float(result.shadow_direction_deg),
                    "polygon": [[int(x), int(y)] for x, y in result.shadow_polygon],
                }
            )

        frame_params = [result.correction_params for result in results]
        coefficient_length = max((len(item.get("coefficients", [])) for item in frame_params), default=0)
        mean_coefficients = []
        for index in range(coefficient_length):
            values = [
                float(item["coefficients"][index])
                for item in frame_params
                if index < len(item.get("coefficients", []))
            ]
            mean_coefficients.append(float(np.mean(values)) if values else 0.0)
        valid_offsets = [
            (float(item.get("offset_x", 0.0)), float(item.get("offset_y", 0.0)))
            for item in frame_params
        ]
        mean_offset = (
            float(np.mean([value[0] for value in valid_offsets])),
            float(np.mean([value[1] for value in valid_offsets])),
        )
        truth_offsets = np.asarray([frame.vignette_offset_truth for frame in frame_list], dtype=np.float64)
        offset_error = float(
            np.mean(
                np.sqrt(
                    (np.asarray([value[0] for value in valid_offsets]) - truth_offsets[:, 0]) ** 2
                    + (np.asarray([value[1] for value in valid_offsets]) - truth_offsets[:, 1]) ** 2
                )
            )
        )
        peak_estimates = [float(item.get("peak_gain", 0.0)) for item in frame_params]
        truth_peaks = [float(frame.vignette_peak_truth) for frame in frame_list]
        peak_error = float(np.mean(np.abs(np.asarray(peak_estimates) - np.asarray(truth_peaks))))
        gain_parameters = {
            "method": "large-opening+decentered-radial-polynomial-flatfield",
            "order": int(self.config.radial_order),
            "mean_coefficients": mean_coefficients,
            "mean_peak_gain": float(np.mean(peak_estimates)),
            "mean_truth_peak": float(np.mean(truth_peaks)),
            "mean_offset": [mean_offset[0], mean_offset[1]],
            "mean_fit_residual": float(
                np.mean([float(item.get("fit_residual", 0.0)) for item in frame_params])
            ),
            "fallback_frames": sum(1 for item in results if item.fit_fallback),
            "frames": [
                {
                    "frame_index": int(result.truth.frame_index),
                    **{
                        key: value
                        for key, value in result.correction_params.items()
                        if key != "gain_field_value"
                    },
                }
                for result in results
            ],
        }

        validation = self._component_validation(results, frame_list, peak_error, offset_error)
        return ComponentResult(
            component_id=component_id,
            frames=results,
            corrected_mean_mk=corrected_mean,
            deshadowed_mean_mk=deshadowed_mean,
            metrics=metrics,
            gain_parameters=gain_parameters,
            validation=validation,
            review_items=sort_review_items(review_items),
            shadow_summaries=shadow_summaries,
            fallback_frames=sum(1 for item in results if item.fit_fallback),
            zero_frames=sum(1 for item in results if item.zero_frame),
        )

    def _component_validation(
        self,
        results: list[FrameResult],
        frames: list[FrameTruth],
        peak_error: float,
        offset_error: float,
    ) -> dict[str, Any]:
        non_zero = [result for result in results if not result.zero_frame]
        if not non_zero:
            return {
                "uniformity_before_std_mk": 0.0,
                "uniformity_after_std_mk": 0.0,
                "uniformity_improvement": 1.0,
                "shadow_hit_rate": 0.0,
                "gain_peak_mean_abs_error": peak_error,
                "gain_offset_mean_error": offset_error,
                "score_region": "all frames are zero",
            }
        non_shadow = np.logical_not(
            np.logical_or.reduce([frame.shadow_annotation for frame in frames if not frame.zero_frame])
        )
        if np.count_nonzero(non_shadow) < 4:
            non_shadow = np.ones_like(non_shadow, dtype=np.bool_)
        raw_stack = np.stack(
            [np.asarray(frame.raw_mk, dtype=np.float64) for frame in frames if not frame.zero_frame],
            axis=0,
        )
        corrected_stack = np.stack([result.corrected_mk for result in non_zero], axis=0)
        raw_values = raw_stack.mean(axis=0)[non_shadow]
        corrected_values = corrected_stack.mean(axis=0)[non_shadow]
        before = float(np.std(raw_values))
        after = float(np.std(corrected_values))
        improvement = before / after if after > 1.0e-9 else float("inf")
        hit_rates = []
        weights = []
        for result in results:
            if result.zero_frame:
                continue
            pixels = int(result.truth.shadow_annotation.sum())
            if pixels > 0:
                hit_rates.append(result.shadow_hit_rate)
                weights.append(pixels)
        if hit_rates:
            weighted_hit = float(np.average(np.asarray(hit_rates), weights=np.asarray(weights)))
        else:
            weighted_hit = 1.0
        return {
            "uniformity_before_std_mk": before,
            "uniformity_after_std_mk": after,
            "uniformity_improvement": float(improvement),
            "shadow_hit_rate": weighted_hit,
            "gain_peak_mean_abs_error": peak_error,
            "gain_offset_mean_error": offset_error,
            "score_region": "pixels never annotated as shadow",
        }

    def analyze_bundle(
        self,
        bundle: SequenceBundle,
        *,
        gain_adjustments: dict[str, float] | None = None,
    ) -> list[ComponentResult]:
        adjustments = gain_adjustments or {}
        grouped: dict[str, list[FrameTruth]] = defaultdict(list)
        for frame in bundle.frames:
            grouped[frame.component_id].append(frame)
        results = [
            self.analyze_component(
                grouped[component_id],
                gain_adjustment=float(adjustments.get(component_id, 1.0)),
            )
            for component_id in sorted(grouped)
        ]
        return results


def validate_gain_peaks(bundle: SequenceBundle, allowed_peak: float) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for frame in bundle.frames:
        if float(frame.vignette_peak_truth) > float(allowed_peak) + 1.0e-9:
            errors.append(
                {
                    "code": "E_GAIN",
                    "component_id": frame.component_id,
                    "frame_index": frame.frame_index,
                    "truth_peak": float(frame.vignette_peak_truth),
                    "allowed_peak": float(allowed_peak),
                }
            )
    return errors


def validate_shadow_annotations(
    component_results: Iterable[ComponentResult],
    minimum_hit_rate: float,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for component in component_results:
        for result in component.frames:
            if result.zero_frame:
                continue
            if int(result.truth.shadow_annotation.sum()) == 0:
                continue
            if float(result.shadow_hit_rate) < float(minimum_hit_rate):
                errors.append(
                    {
                        "code": "E_SHADOW",
                        "component_id": component.component_id,
                        "frame_index": int(result.truth.frame_index),
                        "hit_rate": float(result.shadow_hit_rate),
                        "minimum_hit_rate": float(minimum_hit_rate),
                    }
                )
    return errors
