"""Phoneme-level bias detection against standard pronunciation templates.

Evidence per aligned target phone:

* cosine posterior over the inventory from CMN MFCC segment means versus the
  standard centroids (the reported phoneme posterior);
* context-matched deviation against a neutral canonical reading of the same
  transcript (``canonical.py``);
* spectral centroid / roll-off place distance (sibilant place contrasts);
* frame-energy minima/means around the aligned slot (omission vs blur).

Policy (thresholds declared in the batch config):

* telephone-channel plosives always get a channel guard record and their raw
  bias confidence is multiplied by the declared ``plosive_weight`` (0.35), so
  high-frequency burst attenuation is never reported as a pronunciation error;
* plosives on desktop/network channels are only flagged for omission under a
  strict silence+context rule (their short stochastic bursts are unreliable
  for template deviation);
* substitution needs a strong alternative-template margin or a large sibilant
  spectral-place deviation;
* ambiguous is a calibrated degradation score with no dominant alternative.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import numpy as np

from . import PLOSIVE_PHONES
from .aligner import AlignmentResult
from .features import FrameFeatures
from .phoneme_model import TemplateBank
from .vad import VadResult

SIBILANTS = frozenset({"s", "sh", "z", "c", "zh", "ch"})


@dataclass
class PhonemeFinding:
    recording_id: str
    speaker_id: str
    channel: str
    phone_index: int
    symbol: str
    word: str
    start_frame: int
    end_frame: int
    start_sample: int
    end_sample: int
    kind: str
    actual_phoneme: str | None
    posterior_target: float
    posterior_best: float
    best_phoneme: str
    confidence: float
    channel_factor: float
    adjusted_confidence: float
    channel_confounded: bool
    evidence: dict

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ChannelGuard:
    recording_id: str
    channel: str
    phone_index: int
    symbol: str
    start_sample: int
    end_sample: int
    posterior_target: float
    raw_confidence: float
    channel_factor: float
    adjusted_confidence: float
    would_flag_without_weight: bool
    suppressed: bool
    note: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PhonemeCheckResult:
    findings: list[PhonemeFinding]
    guards: list[ChannelGuard]
    phone_scores: list[dict]


def _clip01(value: float) -> float:
    return float(max(0.0, min(1.0, value)))


def _cosine_posterior(cos_scores: np.ndarray, beta: float) -> np.ndarray:
    logits = beta * cos_scores
    logits = logits - logits.max()
    exp = np.exp(logits)
    return exp / exp.sum()


def check_recording(*, recording_id: str, speaker_id: str, channel: str,
                    feat: FrameFeatures, vad: VadResult, alignment: AlignmentResult,
                    bank: TemplateBank, channel_plosive_weight: float,
                    thresholds: dict,
                    canonical: dict[str, Any] | None = None) -> PhonemeCheckResult:
    flag_confidence = float(thresholds.get("flag_confidence", 0.55))
    cosine_beta = float(thresholds.get("cosine_beta", 12.0))
    guard_posterior = float(thresholds.get("guard_posterior", 0.78))

    om_rms = float(thresholds.get("omit_rel_min_rms", 0.08))
    om_dref = float(thresholds.get("omit_dref", 0.60))
    om_plosive_rms = float(thresholds.get("omit_plosive_rms", 0.05))
    om_plosive_dref = float(thresholds.get("omit_plosive_dref", 0.95))
    sub_margin = float(thresholds.get("sub_cos_margin", 0.12))
    sub_cos_best = float(thresholds.get("sub_cos_best", 0.70))
    sub_cos_target_max = float(thresholds.get("sub_cos_target_max", 0.82))
    sub_spec = float(thresholds.get("sub_spec_dev", 0.35))
    sub_spec_cos = float(thresholds.get("sub_spec_cos", 0.85))
    amb_score_min = float(thresholds.get("amb_score_min", 0.60))
    amb_weak_rms = float(thresholds.get("amb_weak_rms_mean", 0.55))
    amb_weak_dref = float(thresholds.get("amb_weak_dref", 0.15))

    if vad.mask.any():
        speech_mean = feat.mfcc[vad.mask].mean(axis=0, keepdims=True)
        speech_rms = float(feat.rms[vad.mask].mean()) + 1e-9
    else:
        speech_mean = feat.mfcc.mean(axis=0, keepdims=True)
        speech_rms = float(feat.rms.mean()) + 1e-9
    cmf = feat.mfcc - speech_mean
    bank_index = {symbol: i for i, symbol in enumerate(bank.symbols)}
    sil_idx = bank.sil_index

    findings: list[PhonemeFinding] = []
    guards: list[ChannelGuard] = []
    phone_scores: list[dict] = []

    for boundary in alignment.phones:
        f0, f1 = boundary.start_frame, boundary.end_frame_exclusive
        seg_frames = cmf[f0:f1]
        seg_mean = seg_frames.mean(axis=0)

        cos_q = bank.cosine_scores(seg_mean)
        posterior = _cosine_posterior(cos_q, cosine_beta)
        target_idx = bank_index[boundary.symbol]
        cos_tgt = float(cos_q[target_idx])
        p_target = float(posterior[target_idx])
        order = np.argsort(-cos_q)
        best_idx = int(order[0])
        best_symbol = bank.symbols[best_idx]
        cos_best = float(cos_q[best_idx])
        p_best = float(posterior[best_idx])
        speech_order = [int(i) for i in order if i != sil_idx]
        alt_idx = speech_order[0]
        alt_symbol = bank.symbols[alt_idx]
        cos_alt = float(cos_q[alt_idx])
        cos_margin = cos_alt - cos_tgt

        seg_cent = float(feat.centroid[f0:f1].mean())
        seg_roll = float(feat.rolloff[f0:f1].mean())
        spec_dev = bank.spectral_distance(seg_cent, seg_roll, target_idx)

        rms_seg = feat.rms[f0:f1]
        rel_mean = float(rms_seg.mean() / speech_rms)
        lo = max(0, f0 - 2)
        hi = min(feat.n_frames, f1 + 2)
        rel_min = float(feat.rms[lo:hi].min() / speech_rms)

        d_ref: float | None = None
        if canonical is not None and boundary.index in canonical["grid"]:
            c0, c1 = canonical["grid"][boundary.index]
            cref = canonical["cmf"][c0:c1].mean(axis=0)
            denom = np.linalg.norm(seg_mean) * (np.linalg.norm(cref) + 1e-12)
            d_ref = float(1.0 - float(seg_mean @ cref) / denom)

        is_plosive = boundary.symbol in PLOSIVE_PHONES
        is_sibilant = boundary.symbol in SIBILANTS
        phone_channel = channel == "phone_narrowband"
        channel_factor = channel_plosive_weight if is_plosive and phone_channel else 1.0

        kind: str | None = None
        actual: str | None = None
        confidence = 0.0
        rule_hits: list[str] = []
        guard_only = False

        if is_plosive and phone_channel:
            # Channel-attenuation sensitive raw bias; weight down and guard.
            raw_score = max(
                min(1.0, max(0.0, cos_margin) / 0.30),
                min(1.0, spec_dev / 0.50),
                min(1.0, max(0.0, d_ref or 0.0) / 0.80),
                min(1.0, max(0.0, 0.70 - rel_mean) / 0.50))
            confidence = _clip01(0.55 + 0.45 * raw_score)
            adjusted = confidence * channel_factor
            guard_only = True
            rule_hits.append(f"plosive_raw_bias={raw_score:.2f}")
            guards.append(ChannelGuard(
                recording_id=recording_id, channel=channel,
                phone_index=boundary.index, symbol=boundary.symbol,
                start_sample=boundary.start_sample, end_sample=boundary.end_sample,
                posterior_target=round(p_target, 4),
                raw_confidence=round(confidence, 4),
                channel_factor=channel_factor,
                adjusted_confidence=round(adjusted, 4),
                would_flag_without_weight=confidence >= flag_confidence,
                suppressed=confidence >= flag_confidence and adjusted < flag_confidence,
                note="电话窄带高频衰减削弱爆破音 burst，按信道权重下调偏误判定，不记为发音错误"))
        elif is_plosive:
            omission_ok = (rel_min < om_plosive_rms
                           and d_ref is not None and d_ref >= om_plosive_dref)
            if omission_ok:
                kind = "omission"
                confidence = _clip01(0.72 + 0.25 * (1.0 - min(rel_min, 0.05) / 0.05))
                rule_hits.append(f"plosive_silence rmin={rel_min:.3f} dref={d_ref:.2f}")
        else:
            # ---- omission (non-plosive) ----
            omission_ok = (rel_min < om_rms and d_ref is not None and d_ref >= om_dref
                           and (cos_tgt < 0.60 or best_idx == sil_idx or d_ref >= 0.90))
            if omission_ok:
                kind = "omission"
                confidence = _clip01(
                    0.70 + 0.25 * (1.0 - min(rel_min, 0.10) / 0.10)
                    + 0.05 * min(1.0, max(0.0, (d_ref or 0.0) - om_dref) / 0.6))
                rule_hits.append(f"energy_min={rel_min:.3f}")
                rule_hits.append(f"context_dev={d_ref:.2f}")

            # ---- substitution via positive alternative evidence ----
            mfcc_sub = (alt_symbol != boundary.symbol and cos_margin >= sub_margin
                        and cos_alt >= sub_cos_best and cos_tgt <= sub_cos_target_max)
            spec_sub = (is_sibilant and spec_dev >= sub_spec
                        and alt_symbol != boundary.symbol and cos_alt >= sub_spec_cos)
            if kind is None and (mfcc_sub or spec_sub):
                kind = "substitution"
                actual = alt_symbol
                strength = max(
                    min(1.0, max(0.0, cos_margin) / 0.25) if mfcc_sub else 0.0,
                    min(1.0, spec_dev / 0.5) if spec_sub else 0.0)
                confidence = _clip01(0.64 + 0.32 * strength + 0.04 * (1.0 - p_target))
                if mfcc_sub:
                    rule_hits.append(f"cos_margin={cos_margin:.2f}->{alt_symbol}")
                if spec_sub:
                    rule_hits.append(f"spec_dev={spec_dev:.2f}->{alt_symbol}")

            # ---- ambiguous degradation (no dominant alternative) ----
            if kind is None:
                amb_energy = max(0.0, min(1.0, (0.75 - rel_mean) / 0.50))
                amb_context = max(0.0, min(1.0, ((d_ref or 0.0) - 0.20) / 0.30))
                amb_spec = max(0.0, min(1.0, (spec_dev - 0.12) / 0.25))
                amb_score = max(amb_energy, amb_context, amb_spec)
                weak_energy = rel_mean <= amb_weak_rms
                clarity_cue = ((d_ref is not None and d_ref >= amb_weak_dref)
                               or spec_dev >= 0.05 or cos_margin >= 0.08)
                energy_rule = weak_energy and clarity_cue
                if amb_score >= amb_score_min or energy_rule:
                    kind = "ambiguous"
                    strength = max(amb_score, 0.6 if energy_rule else 0.0)
                    confidence = _clip01(0.62 + 0.30 * strength + 0.08 * (1.0 - p_target))
                    rule_hits.append(
                        f"amb_score={amb_score:.2f}(e={amb_energy:.2f},c={amb_context:.2f},s={amb_spec:.2f})"
                        + ("; weak-energy clarity rule" if energy_rule else ""))

        adjusted = confidence * channel_factor
        channel_confounded = is_plosive and phone_channel

        phone_scores.append({
            "recording_id": recording_id,
            "phone_index": boundary.index,
            "symbol": boundary.symbol,
            "word": boundary.word,
            "start_frame": f0,
            "end_frame": f1,
            "start_sample": boundary.start_sample,
            "end_sample": boundary.end_sample,
            "posterior_target": round(p_target, 4),
            "posterior_best": round(p_best, 4),
            "best_phoneme": best_symbol,
            "cosine_target": round(cos_tgt, 4),
            "cosine_alternative": round(cos_alt, 4),
            "cosine_margin": round(cos_margin, 4),
            "spectral_distance": round(spec_dev, 4),
            "context_deviation": round(d_ref, 4) if d_ref is not None else None,
            "relative_rms_mean": round(rel_mean, 4),
            "relative_rms_min": round(rel_min, 4),
            "raw_confidence": round(confidence, 4),
            "channel_factor": channel_factor,
            "adjusted_confidence": round(adjusted, 4),
            "classified_kind": kind,
            "rule_hits": "; ".join(rule_hits),
        })

        if not guard_only and channel_confounded and (
                p_target < guard_posterior or confidence >= flag_confidence):
            # Safety net (the dedicated phone-plosive path above handles all
            # telephone plosives); keep a guard record if reached.
            would_flag = kind is not None and confidence >= flag_confidence
            suppressed = would_flag and adjusted < flag_confidence
            guards.append(ChannelGuard(
                recording_id=recording_id, channel=channel,
                phone_index=boundary.index, symbol=boundary.symbol,
                start_sample=boundary.start_sample, end_sample=boundary.end_sample,
                posterior_target=round(p_target, 4),
                raw_confidence=round(confidence, 4),
                channel_factor=channel_factor,
                adjusted_confidence=round(adjusted, 4),
                would_flag_without_weight=would_flag,
                suppressed=suppressed,
                note="电话信道爆破音偏离记录"))

        if kind is not None and adjusted >= flag_confidence:
            findings.append(PhonemeFinding(
                recording_id=recording_id, speaker_id=speaker_id, channel=channel,
                phone_index=boundary.index, symbol=boundary.symbol, word=boundary.word,
                start_frame=f0, end_frame=f1,
                start_sample=boundary.start_sample, end_sample=boundary.end_sample,
                kind=kind, actual_phoneme=actual,
                posterior_target=round(p_target, 4), posterior_best=round(p_best, 4),
                best_phoneme=best_symbol,
                confidence=round(confidence, 4), channel_factor=channel_factor,
                adjusted_confidence=round(adjusted, 4),
                channel_confounded=channel_confounded,
                evidence={
                    "cosine_target": round(cos_tgt, 4),
                    "cosine_alternative": round(cos_alt, 4),
                    "cosine_margin": round(cos_margin, 4),
                    "spectral_distance": round(spec_dev, 4),
                    "context_deviation": round(d_ref, 4) if d_ref is not None else None,
                    "relative_rms_mean": round(rel_mean, 4),
                    "relative_rms_min": round(rel_min, 4),
                    "rule_hits": rule_hits,
                }))

    return PhonemeCheckResult(findings=findings, guards=guards, phone_scores=phone_scores)
