"""End-to-end batch verification pipeline.

Order: validate batch -> read audio/features/VAD -> channel-group CMN ->
main + pre-CMN embeddings and reference scorer -> template bank -> forced
alignment -> phoneme checking -> pairwise decisions / candidate matching ->
comparison metrics -> administrator report data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .aligner import align_recording
from .canonical import build_canonical_map
from .dictionary import expand_text
from .embeddings import build_embeddings, classify_pair
from .features import apply_channel_cmn, compute_features
from .phoneme_check import check_recording
from .phoneme_model import build_template_bank
from .reference_scorer import reference_cosine_matrix, spearman_rank_correlation
from .validate import validate_batch
from .vad import detect_speech
from .wavio import read_wav


@dataclass
class PipelineResult:
    batch_dir: Path
    manifest: dict[str, Any]
    ids: list[str]
    features: dict[str, Any]
    vads: dict[str, Any]
    emb_main: Any
    emb_pre: Any
    ref_matrix: np.ndarray
    ref_ids: list[str]
    cmn_means: dict[str, np.ndarray]
    bank: Any
    alignments: dict[str, Any]
    checks: dict[str, Any]
    report: dict[str, Any] = field(default_factory=dict)


def _percentile_rank_mean(values: list[float], target_idx: list[int]) -> float:
    arr = np.asarray(values, dtype=np.float64)
    if arr.size == 0:
        return 0.0
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(arr.size)
    ranks[order] = np.arange(1, arr.size + 1) / arr.size  # 1 = lowest
    return float(np.mean(ranks[target_idx]))


def run_pipeline(batch_dir: str | Path) -> PipelineResult:
    batch_dir = Path(batch_dir)
    manifest = validate_batch(batch_dir)  # raises BatchValidationError

    ids = [str(r["id"]) for r in manifest["recordings"]]
    rec_by_id = {str(r["id"]): r for r in manifest["recordings"]}
    sr = int(manifest["sample_rate"])
    frame_length = int(manifest["frame_length_samples"])
    frame_shift = int(manifest["frame_shift_samples"])
    n_mfcc = int(manifest.get("n_mfcc", 13))
    n_mels = int(manifest.get("n_mels", 40))
    thresholds = dict(manifest.get("thresholds", {}))
    accept_cos = float(thresholds["accept_cos"])
    review_cos = float(thresholds["review_cos"])
    candidate_margin_min = float(thresholds.get("candidate_margin_min", 0.05))
    candidate_accept_cos = float(thresholds.get("candidate_accept_cos", accept_cos))
    channel_meta = {str(c["id"]): c for c in manifest["channels"]}
    channel_weight = {cid: float(c.get("plosive_weight", 1.0))
                      for cid, c in channel_meta.items()}

    features: dict[str, Any] = {}
    vads: dict[str, Any] = {}
    audio_by_id: dict[str, tuple[int, np.ndarray]] = {}
    for rid in ids:
        rec = rec_by_id[rid]
        file_sr, samples, _meta = read_wav(batch_dir / rec["audio_file"])
        if file_sr != sr:
            raise ValueError(f"{rid}: sample rate {file_sr} != declared {sr}")
        audio_by_id[rid] = (file_sr, samples)
        feat = compute_features(samples, sr, frame_length, frame_shift,
                                n_mfcc=n_mfcc, n_mels=n_mels, preemph=0.97)
        feat.recording_id = rid
        features[rid] = feat
        vads[rid] = detect_speech(feat.rms, frame_length, frame_shift)

    channel_of = {rid: str(rec_by_id[rid]["channel"]) for rid in ids}
    speaker_of = {rid: str(rec_by_id[rid]["speaker_id"]) for rid in ids}
    cmn_means = apply_channel_cmn(features, channel_of)

    emb_main = build_embeddings(features, vads, ids, compensated=True, whiten=True)
    emb_pre = build_embeddings(features, vads, ids, compensated=False, whiten=True)
    ref_ids, ref_matrix = reference_cosine_matrix(audio_by_id, frame_length, frame_shift)
    if ref_ids != ids:
        raise RuntimeError("reference scorer id order mismatch")

    bank = build_template_bank(
        sr, frame_length, frame_shift, n_mfcc=n_mfcc, n_mels=n_mels, preemph=0.97,
        texts=[str(r["text"]) for r in manifest["recordings"]],
        temperature=float(thresholds.get("template_temperature", 8.0)))
    canonical_by_text = build_canonical_map(
        [str(r["text"]) for r in manifest["recordings"]],
        sr, frame_length, frame_shift, n_mfcc, n_mels)

    alignments: dict[str, Any] = {}
    checks: dict[str, Any] = {}
    alignment_errors: list[dict] = []
    tokens_by_id: dict[str, list] = {}
    for rid in ids:
        text = str(rec_by_id[rid]["text"])
        _symbols, tokens = expand_text(text)
        tokens_by_id[rid] = tokens
        alignment = align_recording(rid, features[rid], vads[rid], bank, tokens)
        alignments[rid] = alignment
        if not alignment.ok:
            alignment_errors.append({
                "recording_id": rid, "code": alignment.error_code,
                "message": alignment.error_message})
            checks[rid] = None
            continue
        checks[rid] = check_recording(
            recording_id=rid, speaker_id=speaker_of[rid], channel=channel_of[rid],
            feat=features[rid], vad=vads[rid], alignment=alignment, bank=bank,
            channel_plosive_weight=channel_weight[channel_of[rid]],
            thresholds=thresholds, canonical=canonical_by_text[str(rec_by_id[rid]["text"])])

    # ---- pairwise matrices / decisions ----
    pairs: list[dict[str, Any]] = []
    pair_scores_main: list[float] = []
    pair_scores_pre: list[float] = []
    pair_scores_ref: list[float] = []
    cross_same_flags: list[int] = []
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            ia, ib = ids[a], ids[b]
            s_main = float(emb_main.matrix[a, b])
            s_pre = float(emb_pre.matrix[a, b])
            s_ref = float(ref_matrix[a, b])
            same_speaker = speaker_of[ia] == speaker_of[ib]
            same_channel = channel_of[ia] == channel_of[ib]
            cross_same = same_speaker and not same_channel
            pair = {
                "pair_id": f"{ia}__{ib}",
                "recording_a": ia, "recording_b": ib,
                "speaker_a": speaker_of[ia], "speaker_b": speaker_of[ib],
                "channel_a": channel_of[ia], "channel_b": channel_of[ib],
                "registered_same_speaker": same_speaker,
                "same_channel": same_channel,
                "same_speaker_cross_channel": cross_same,
                "score_main_cmn": round(s_main, 6),
                "score_pre_cmn": round(s_pre, 6),
                "score_reference_raw": round(s_ref, 6),
                "threshold_accept_cos": accept_cos,
                "threshold_review_cos": review_cos,
                "verdict_main": classify_pair(s_main, accept_cos, review_cos),
                "verdict_pre_cmn": classify_pair(s_pre, accept_cos, review_cos),
                "verdict_reference": classify_pair(s_ref, accept_cos, review_cos),
            }
            pairs.append(pair)
            pair_scores_main.append(s_main)
            pair_scores_pre.append(s_pre)
            pair_scores_ref.append(s_ref)
            cross_same_flags.append(1 if cross_same else 0)

    cross_indices = [i for i, flag in enumerate(cross_same_flags) if flag]

    def ranking_block(scores: list[float]) -> dict[str, Any]:
        target_scores = [scores[i] for i in cross_indices]
        other_scores = [s for i, s in enumerate(scores) if i not in set(cross_indices)]
        return {
            "mean_same_cross_score": round(float(np.mean(target_scores)), 4),
            "min_same_cross_score": round(float(np.min(target_scores)), 4),
            "max_same_cross_score": round(float(np.max(target_scores)), 4),
            "mean_other_pair_score": round(float(np.mean(other_scores)), 4),
            "mean_percentile_rank_same_cross": round(
                _percentile_rank_mean(scores, cross_indices), 4),
            "spearman_score_vs_cross_same_label": round(
                spearman_rank_correlation(np.asarray(scores),
                                          np.asarray(cross_same_flags, dtype=float)), 4),
        }

    ranking_main = ranking_block(pair_scores_main)
    ranking_pre = ranking_block(pair_scores_pre)
    ranking_ref = ranking_block(pair_scores_ref)

    before_after = [
        {
            "pair_id": pairs[i]["pair_id"],
            "recording_a": pairs[i]["recording_a"],
            "recording_b": pairs[i]["recording_b"],
            "speaker_id": pairs[i]["speaker_a"],
            "channel_a": pairs[i]["channel_a"],
            "channel_b": pairs[i]["channel_b"],
            "score_before_cmn": pairs[i]["score_pre_cmn"],
            "score_after_cmn": pairs[i]["score_main_cmn"],
            "score_delta": round(pairs[i]["score_main_cmn"] - pairs[i]["score_pre_cmn"], 6),
        }
        for i in cross_indices
    ]
    before_after.sort(key=lambda row: row["pair_id"])

    spearman_main_ref = spearman_rank_correlation(
        np.asarray(pair_scores_main), np.asarray(pair_scores_ref))
    spearman_main_pre = spearman_rank_correlation(
        np.asarray(pair_scores_main), np.asarray(pair_scores_pre))

    disagreements = []
    for pair in pairs:
        if pair["verdict_main"] != pair["verdict_reference"]:
            disagreements.append({
                "pair_id": pair["pair_id"],
                "recording_a": pair["recording_a"],
                "recording_b": pair["recording_b"],
                "registered_same_speaker": pair["registered_same_speaker"],
                "main_score": pair["score_main_cmn"],
                "main_verdict": pair["verdict_main"],
                "reference_score": pair["score_reference_raw"],
                "reference_verdict": pair["verdict_reference"],
                "threshold_accept_cos": accept_cos,
                "threshold_review_cos": review_cos,
            })
    disagreements.sort(key=lambda row: row["pair_id"])

    main_pre_verdict_changes = [
        {"pair_id": p["pair_id"], "pre_verdict": p["verdict_pre_cmn"],
         "main_verdict": p["verdict_main"], "score_pre": p["score_pre_cmn"],
         "score_main": p["score_main_cmn"]}
        for p in pairs if p["verdict_pre_cmn"] != p["verdict_main"]
    ]
    main_pre_verdict_changes.sort(key=lambda row: row["pair_id"])

    # ---- candidate reference matching per recording ----
    candidate_ids = [str(s["id"]) for s in manifest["speakers"]]
    ref_recs_by_speaker: dict[str, list[str]] = {sid: [] for sid in candidate_ids}
    for rid in ids:
        rec = rec_by_id[rid]
        if rec.get("role") == "reference":
            ref_recs_by_speaker.setdefault(speaker_of[rid], []).append(rid)
    candidate_emb: dict[str, np.ndarray] = {}
    for sid in candidate_ids:
        ref_rids = ref_recs_by_speaker.get(sid, [])
        vec = np.mean([emb_main.embeddings[ids.index(r)] for r in ref_rids], axis=0)
        candidate_emb[sid] = vec / (np.linalg.norm(vec) + 1e-12)

    recording_matches: list[dict[str, Any]] = []
    for rid in sorted(ids):
        rec = rec_by_id[rid]
        row_scores = {sid: float(emb_main.embeddings[ids.index(rid)] @ candidate_emb[sid])
                     for sid in candidate_ids}
        ranking = sorted(
            ({"candidate_id": sid, "score": round(score, 6)}
             for sid, score in row_scores.items()),
            key=lambda row: -row["score"])
        registered = speaker_of[rid]
        registered_score = row_scores[registered]
        best = ranking[0]
        margin = best["score"] - ranking[1]["score"] if len(ranking) > 1 else 1.0
        threshold_verdict = classify_pair(registered_score, accept_cos, review_cos)
        # Workflow three-tier decision for the administrator's ticket:
        # a confident identity needs the top candidate to be clear (margin)
        # and its score above the accept threshold; otherwise the recording
        # goes to manual review (including near-ties between timbre-similar
        # candidates and low-score cross-channel shifts).
        if best["candidate_id"] == registered:
            if registered_score >= candidate_accept_cos and margin >= candidate_margin_min:
                verdict = "accept"
            else:
                verdict = "manual_review"
        else:
            if best["score"] >= candidate_accept_cos and margin >= candidate_margin_min:
                verdict = "reject"
            else:
                verdict = "manual_review"
        recording_matches.append({
            "recording_id": rid,
            "role": str(rec.get("role", "query")),
            "registered_speaker": registered,
            "channel": channel_of[rid],
            "text": rec.get("text", ""),
            "duration_s": rec.get("duration_s"),
            "candidate_scores": ranking,
            "best_candidate": best["candidate_id"],
            "best_score": round(best["score"], 6),
            "candidate_margin": round(margin, 6),
            "registered_score": round(registered_score, 6),
            "identity_verdict": verdict,
            "threshold_verdict": threshold_verdict,
            "prediction_matches_registered": best["candidate_id"] == registered,
        })

    # ---- phoneme findings / guards ----
    findings: list[dict[str, Any]] = []
    guards: list[dict[str, Any]] = []
    phone_scores: list[dict[str, Any]] = []
    for rid in ids:
        check = checks[rid]
        if check is None:
            continue
        for finding in check.findings:
            findings.append(finding.to_dict())
        for guard in check.guards:
            guards.append(guard.to_dict())
        phone_scores.extend(check.phone_scores)
    findings.sort(key=lambda f: (f["recording_id"], f["phone_index"]))
    guards.sort(key=lambda g: (g["recording_id"], g["phone_index"]))
    phone_scores.sort(key=lambda row: (row["recording_id"], row["phone_index"]))
    suppressions = [g for g in guards if g["suppressed"]]

    recording_stats = []
    for rid in sorted(ids):
        feat = features[rid]
        vad = vads[rid]
        alignment = alignments[rid]
        recording_stats.append({
            "recording_id": rid,
            "role": rec_by_id[rid].get("role"),
            "speaker_id": speaker_of[rid],
            "channel": channel_of[rid],
            "duration_s": rec_by_id[rid].get("duration_s"),
            "n_samples": rec_by_id[rid].get("n_samples"),
            "n_frames": int(feat.n_frames),
            "vad_speech_frames": int(vad.mask.sum()),
            "vad_segments": len(vad.segments),
            "mean_centroid_norm": round(float(feat.centroid.mean()), 4),
            "mean_rolloff_norm": round(float(feat.rolloff.mean()), 4),
            "mean_zcr": round(float(feat.zcr.mean()), 4),
            "alignment_ok": alignment.ok,
            "aligned_phone_count": len(alignment.phones),
            "alignment_error": alignment.error_message,
        })

    verdict_counts = {"accept": 0, "manual_review": 0, "reject": 0}
    for pair in pairs:
        verdict_counts[pair["verdict_main"]] += 1
    recording_verdict_counts = {"accept": 0, "manual_review": 0, "reject": 0}
    for row in recording_matches:
        recording_verdict_counts[row["identity_verdict"]] += 1
    finding_kind_counts = {"substitution": 0, "omission": 0, "ambiguous": 0}
    for f in findings:
        finding_kind_counts[f["kind"]] += 1

    review_recording_items = [row for row in recording_matches
                              if row["identity_verdict"] == "manual_review"]
    review_pair_items = [p for p in pairs if p["verdict_main"] == "manual_review"]

    report: dict[str, Any] = {
        "schema": "legal-aid-admin-report/1",
        "batch_id": manifest.get("batch_id"),
        "tool_version": "1.0.0",
        "parameters": {
            "sample_rate": sr,
            "frame_length_samples": frame_length,
            "frame_shift_samples": frame_shift,
            "n_mfcc": n_mfcc,
            "n_mels": n_mels,
            "preemphasis": 0.97,
            "thresholds": thresholds,
            "embedding_dimension": emb_main.dimension,
            "cmn_group_means_norm": {
                ch: round(float(np.linalg.norm(mean_vec)), 4)
                for ch, mean_vec in cmn_means.items()},
        },
        "channels": manifest["channels"],
        "speakers": manifest["speakers"],
        "validation": {"status": "ok", "issues": []},
        "recording_stats": recording_stats,
        "similarity_matrix": {
            "ids": ids,
            "main_cmn": np.round(emb_main.matrix, 6).tolist(),
            "pre_cmn": np.round(emb_pre.matrix, 6).tolist(),
            "reference_raw": np.round(ref_matrix, 6).tolist(),
        },
        "pair_decisions": pairs,
        "verdict_counts": verdict_counts,
        "recording_matches": recording_matches,
        "recording_verdict_counts": recording_verdict_counts,
        "review_recording_items": review_recording_items,
        "review_pair_items": review_pair_items,
        "cmn_before_after_cross_channel": before_after,
        "ranking_comparison": {
            "main_cmn": ranking_main,
            "pre_cmn_no_compensation": ranking_pre,
            "reference_raw_simple": ranking_ref,
            "spearman_main_vs_reference_all_pairs": round(float(spearman_main_ref), 4),
            "spearman_main_vs_precmn_all_pairs": round(float(spearman_main_pre), 4),
        },
        "reference_disagreements": disagreements,
        "cmn_verdict_changes": main_pre_verdict_changes,
        "alignment_errors": alignment_errors,
        "phoneme_findings": findings,
        "phoneme_finding_counts": finding_kind_counts,
        "channel_guards": guards,
        "channel_suppressions": suppressions,
        "phone_scores": phone_scores,
        "summary": {
            "recording_count": len(ids),
            "pair_count": len(pairs),
            "candidate_count": len(candidate_ids),
            "alignment_error_count": len(alignment_errors),
            "phoneme_finding_count": len(findings),
            "channel_guard_count": len(guards),
            "channel_suppression_count": len(suppressions),
            "review_recording_count": len(review_recording_items),
            "review_pair_count": len(review_pair_items),
            "reference_disagreement_count": len(disagreements),
        },
    }

    return PipelineResult(
        batch_dir=batch_dir, manifest=manifest, ids=ids, features=features, vads=vads,
        emb_main=emb_main, emb_pre=emb_pre, ref_matrix=ref_matrix, ref_ids=ref_ids,
        cmn_means=cmn_means, bank=bank, alignments=alignments, checks=checks, report=report)
