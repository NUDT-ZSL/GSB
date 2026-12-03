"""Replayable evidence records for transient impact findings."""

from __future__ import annotations

import numpy as np

from .classifier import BAND_LABELS


def build_impact_evidence(
    events: list[dict],
    features: dict,
    sample_rate: int,
    noise_tier: str,
    analysis: dict,
) -> list[dict]:
    evidence = []
    for event in events:
        if event.get("event_type") != "impact":
            continue
        start_frame = int(event["start_frame"])
        end_frame = int(event["end_frame"])
        start_sample = int(event["start_sample"])
        end_sample = int(event["end_sample"])
        band_profile = np.asarray(event["band_profile"], dtype=np.float64)
        occupied_bands = [
            {
                "band": BAND_LABELS[index],
                "fraction": round(float(band_profile[index]), 5),
            }
            for index in range(4)
            if band_profile[index] >= 0.05
        ]
        local_energy = features["energy_db"][start_frame : end_frame + 1]
        background = float(event["background_db"])
        peak_energy = float(np.max(local_energy)) if len(local_energy) else background
        event_median = float(np.median(local_energy)) if len(local_energy) else background
        active_median = (
            float(np.median(local_energy[local_energy >= np.quantile(local_energy, 0.80)]))
            if len(local_energy)
            else background
        )
        evidence_confidence = float(
            np.clip(
                0.52
                + 0.25 * min(max(event["confidence"], 0.0), 1.0)
                + 0.23 * min(max((peak_energy - background) / 24.0, 0.0), 1.0),
                0.05,
                0.99,
            )
        )
        if evidence_confidence >= 0.72:
            recommendation = "置信度较高：建议立即派单现场检修，并回放证据区间复核。"
        elif evidence_confidence >= 0.55:
            recommendation = "置信度中等：建议先回放证据区间，再由调度员确认是否立即派单。"
        else:
            recommendation = "置信度较低：优先更换录音位置或补充门控参数，暂不建议仅凭本段立即派单。"
        evidence.append(
            {
                "evidence_id": f"evidence_{len(evidence) + 1:03d}",
                "event_id": event["detected_id"],
                "noise_tier": noise_tier,
                "recording_interval": {
                    "start_sample": start_sample,
                    "end_sample": end_sample,
                    "start_seconds": round(start_sample / sample_rate, 6),
                    "end_seconds": round(end_sample / sample_rate, 6),
                },
                "occupied_bands": occupied_bands,
                "rhythm_evidence": {
                    "repetition_period_s": round(float(event["rhythm_period_s"]), 6),
                    "repetition_count": int(event["envelope_peak_count"]),
                    "modulation_rate_hz": round(float(event["modulation_rate_hz"]), 6),
                },
                "energy_evidence": {
                    "background_db": round(background, 5),
                    "event_median_db": round(event_median, 5),
                    "active_frame_median_db": round(active_median, 5),
                    "event_peak_db": round(peak_energy, 5),
                    "peak_to_background_db": round(peak_energy - background, 5),
                    "active_median_to_background_db": round(active_median - background, 5),
                    "energy_contrast_db": round(float(event["energy_contrast_db"]), 5),
                },
                "transient_evidence": {
                    "modulation_type": event["modulation_type"],
                    "harmonicity": round(float(event["harmonicity"]), 5),
                    "spectral_flatness": round(float(event["flatness"]), 5),
                    "crest_db": round(float(event["crest_db"]), 5),
                    "envelope_fluctuation_rate_hz": round(
                        float(event["modulation_rate_hz"]), 5
                    ),
                },
                "confidence": round(evidence_confidence, 5),
                "recommended_action": recommendation,
                "analysis_thresholds": {
                    "onset_margin_db": float(analysis["onset_margin_db"]),
                    "release_margin_db": float(analysis["release_margin_db"]),
                    "transient_fluctuation_rate_hz": float(
                        analysis["transient_fluctuation_rate_hz"]
                    ),
                },
            }
        )
    return evidence
