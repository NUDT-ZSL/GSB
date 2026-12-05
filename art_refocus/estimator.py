"""Per-frame, per-depth-layer defocus radius estimation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .calibration import (
    FEATURE_NAMES,
    FEATURE_SCALES_GRADIENT,
    FEATURE_SCALES_HIGHPASS,
    CalibrationResult,
    response_features,
)
from .validation import FrameRecord, ValidationResult


@dataclass
class LayerRadiusEstimate:
    layer_index: int
    raw_radius: float
    radius: float
    synthesis_radius: float
    truth: float
    applied: float | None
    bias: float
    reliable: bool
    fallback_used: bool
    reason: str | None
    features: np.ndarray
    calibration_family: str

    def as_dict(self, frame_id: int, layer_name: str) -> dict[str, Any]:
        return {
            "frame_id": frame_id,
            "layer_index": self.layer_index,
            "layer": layer_name,
            "radius_estimate_px": float(self.radius),
            "raw_radius_estimate_px": float(self.raw_radius),
            "synthesis_radius_px": float(self.synthesis_radius),
            "radius_truth_px": float(self.truth),
            "radius_applied_or_null": None if self.applied is None else float(self.applied),
            "bias_px": float(self.bias),
            "absolute_bias_px": float(abs(self.bias)),
            "reliable": bool(self.reliable),
            "fallback_used": bool(self.fallback_used),
            "reason": self.reason,
            "calibration_family": self.calibration_family,
        }


@dataclass
class FrameRadiusResult:
    frame_id: int
    mask_version: str
    focus_depth: float
    layers: tuple[LayerRadiusEstimate, ...]

    @property
    def radii(self) -> np.ndarray:
        return np.asarray([layer.radius for layer in self.layers], dtype=np.float64)

    @property
    def synthesis_radii(self) -> np.ndarray:
        return np.asarray([layer.synthesis_radius for layer in self.layers], dtype=np.float64)

    @property
    def reliable(self) -> np.ndarray:
        return np.asarray([layer.reliable for layer in self.layers], dtype=bool)

    @property
    def truth(self) -> np.ndarray:
        return np.asarray([layer.truth for layer in self.layers], dtype=np.float64)

    @property
    def applied(self) -> np.ndarray:
        return np.asarray(
            [
                np.nan if layer.applied is None else layer.applied for layer in self.layers
            ],
            dtype=np.float64,
        )

    @property
    def bias(self) -> np.ndarray:
        return np.asarray([layer.bias for layer in self.layers], dtype=np.float64)

    @property
    def fallback_used(self) -> np.ndarray:
        return np.asarray([layer.fallback_used for layer in self.layers], dtype=bool)

    @property
    def features(self) -> np.ndarray:
        return np.stack([layer.features for layer in self.layers], axis=0)


def estimate_frame(
    frame: FrameRecord,
    calibration: CalibrationResult,
) -> FrameRadiusResult:
    estimates: list[LayerRadiusEstimate] = []
    for layer_index in range(frame.layer_count):
        weights = (frame.layer_valid_masks[:, :, layer_index] & frame.valid_mask).astype(
            np.float64
        )
        truth = float(frame.radius_truth[layer_index])
        applied = (
            float(frame.radius_applied[layer_index])
            if frame.radius_applied is not None
            else None
        )
        family = layer_texture_family(frame, layer_index)
        family_model = calibration.model_for_family(family)
        try:
            features = response_features(frame.image, weights)
            raw = float(calibration.predict_features(features[None, :], family)[0])
            reliable, reason = calibration.is_reliable(raw, family)
            synthesis_radius, fallback, fallback_reason = calibration.clamp_for_synthesis(
                raw, family
            )
            if reason is None:
                reason = fallback_reason
        except Exception as exc:
            features = np.full(len(FEATURE_NAMES), np.nan, dtype=np.float64)
            raw = float("nan")
            reliable = False
            reason = f"feature_extraction_failed: {exc}"
            synthesis_radius = float(np.mean(family_model.reliable_range))
            fallback = True
        estimates.append(
            LayerRadiusEstimate(
                layer_index=layer_index,
                raw_radius=raw,
                radius=raw,
                synthesis_radius=float(synthesis_radius),
                truth=truth,
                applied=applied,
                bias=float(raw - truth) if np.isfinite(raw) else float("nan"),
                reliable=bool(reliable),
                fallback_used=bool(fallback),
                reason=reason,
                features=features,
                calibration_family=family_model.family,
            )
        )

    finite_fallback = [
        layer.synthesis_radius for layer in estimates if np.isfinite(layer.synthesis_radius)
    ]
    default_fallback = float(np.median(finite_fallback)) if finite_fallback else float(
        np.mean(calibration.model_for_family(None).reliable_range)
    )
    for index, layer in enumerate(estimates):
        if not np.isfinite(layer.synthesis_radius):
            replacement = default_fallback
            layer.synthesis_radius = replacement
            layer.fallback_used = True
            if layer.reason is None:
                layer.reason = "no_finite_radius_fallback"
            estimates[index] = layer
    return FrameRadiusResult(
        frame_id=frame.frame_id,
        mask_version=frame.mask_version,
        focus_depth=frame.focus_depth,
        layers=tuple(estimates),
    )


def layer_texture_family(frame: FrameRecord, layer_index: int) -> str:
    name = frame.layer_names[layer_index].lower()
    if any(token in name for token in ("fore", "front", "前景")):
        return "foreground"
    if any(token in name for token in ("back", "背景")):
        return "background"
    if any(token in name for token in ("subject", "glaze", "釉", "主体", "mid")):
        return "subject"
    depths = np.asarray(frame.layer_depths, dtype=np.float64)
    order = int(np.argsort(depths).tolist().index(layer_index))
    if order == 0:
        return "foreground"
    if order == len(depths) - 1:
        return "background"
    return "subject"


def estimate_sequence(
    validation: ValidationResult,
    calibration: CalibrationResult,
) -> list[FrameRadiusResult]:
    return [estimate_frame(frame, calibration) for frame in validation.accepted]


def aggregate_estimates(
    results: list[FrameRadiusResult],
    layer_names: tuple[str, ...],
) -> dict[str, np.ndarray]:
    if not results:
        return {
            "frame_ids": np.empty(0, dtype=np.int64),
            "layer_indices": np.arange(len(layer_names), dtype=np.int32),
        }
    frame_ids = np.asarray([result.frame_id for result in results], dtype=np.int64)
    radii = np.stack([result.radii for result in results], axis=0)
    raw_radii = np.stack(
        [[layer.raw_radius for layer in result.layers] for result in results], axis=0
    )
    synthesis_radii = np.stack([result.synthesis_radii for result in results], axis=0)
    truth = np.stack([result.truth for result in results], axis=0)
    applied = np.stack([result.applied for result in results], axis=0)
    bias = np.stack([result.bias for result in results], axis=0)
    reliable = np.stack([result.reliable for result in results], axis=0)
    fallback = np.stack([result.fallback_used for result in results], axis=0)
    focus_depths = np.asarray([result.focus_depth for result in results], dtype=np.float64)
    features = np.stack([result.features for result in results], axis=0)
    mask_versions = np.asarray([result.mask_version for result in results], dtype="U64")
    calibration_families = np.asarray(
        [[layer.calibration_family for layer in result.layers] for result in results],
        dtype="U24",
    )
    unreliable_reasons = np.asarray(
        [
            ["" if layer.reason is None else layer.reason for layer in result.layers]
            for result in results
        ],
        dtype="U96",
    )
    return {
        "frame_ids": frame_ids,
        "layer_indices": np.arange(len(layer_names), dtype=np.int32),
        "layer_names": np.asarray(layer_names, dtype="U32"),
        "radii": radii.astype(np.float32),
        "raw_radii": raw_radii.astype(np.float32),
        "synthesis_radii": synthesis_radii.astype(np.float32),
        "radius_truth": truth.astype(np.float32),
        "radius_applied": applied.astype(np.float32),
        "bias": bias.astype(np.float32),
        "reliable": reliable,
        "fallback_used": fallback,
        "focus_depths": focus_depths.astype(np.float32),
        "features": features.astype(np.float32),
        "mask_versions": mask_versions,
        "feature_names": np.asarray(FEATURE_NAMES, dtype="U32"),
        "feature_scales_highpass": np.asarray(FEATURE_SCALES_HIGHPASS, dtype=np.float32),
        "feature_scales_gradient": np.asarray(FEATURE_SCALES_GRADIENT, dtype=np.float32),
        "calibration_families": calibration_families,
        "unreliable_reasons": unreliable_reasons,
    }


def build_bias_report(
    results: list[FrameRadiusResult],
    layer_names: tuple[str, ...],
    *,
    tolerance_px: float = 0.8,
    mismatch_tolerance_px: float = 0.35,
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    fallback_count = 0
    out_of_tolerance_count = 0
    mismatch_count = 0
    for result in results:
        for layer in result.layers:
            record = layer.as_dict(result.frame_id, layer_names[layer.layer_index])
            if layer.applied is not None and abs(layer.applied - layer.truth) > mismatch_tolerance_px:
                record["suspect_injected_radius_upstream"] = True
                mismatch_count += 1
            else:
                record["suspect_injected_radius_upstream"] = False
            record["over_estimate_tolerance"] = bool(
                np.isfinite(layer.bias) and abs(layer.bias) > tolerance_px
            )
            if record["over_estimate_tolerance"]:
                out_of_tolerance_count += 1
            if layer.fallback_used:
                fallback_count += 1
            entries.append(record)
    absolute_bias = np.asarray(
        [abs(float(entry["bias_px"])) for entry in entries if np.isfinite(entry["bias_px"])]
    )
    signed_bias = np.asarray(
        [float(entry["bias_px"]) for entry in entries if np.isfinite(entry["bias_px"])]
    )
    return {
        "schema_version": 1,
        "tolerance_px": tolerance_px,
        "mismatch_tolerance_px": mismatch_tolerance_px,
        "summary": {
            "layer_estimates": len(entries),
            "mean_bias_px": float(signed_bias.mean()) if signed_bias.size else None,
            "mean_absolute_bias_px": float(absolute_bias.mean()) if absolute_bias.size else None,
            "max_absolute_bias_px": float(absolute_bias.max()) if absolute_bias.size else None,
            "over_tolerance_count": out_of_tolerance_count,
            "fallback_count": fallback_count,
            "suspect_upstream_radius_count": mismatch_count,
        },
        "layers": entries,
    }


def format_estimate_text(
    results: list[FrameRadiusResult],
    layer_names: tuple[str, ...],
) -> str:
    lines = [
        "PER-FRAME RADIUS ESTIMATES (pixels)",
        "frame  layer         estimate  synthesis  truth  bias   reliable",
    ]
    for result in results:
        for layer in result.layers:
            raw_text = "nan" if not np.isfinite(layer.radius) else f"{layer.radius:8.3f}"
            lines.append(
                f"{result.frame_id:5d}  {layer_names[layer.layer_index]:<12} "
                f"{raw_text}  {layer.synthesis_radius:9.3f}  {layer.truth:5.3f}  "
                f"{layer.bias:+6.3f}  "
                f"{'yes' if layer.reliable else 'NO '}"
            )
    return "\n".join(lines) + "\n"

