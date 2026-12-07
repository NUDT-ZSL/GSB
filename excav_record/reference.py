"""Independent reference checker (does NOT import the merge/timestamp flow).

Given only the embedded ``truth.json`` for a sample, this module re-derives:

* adjacent-segment interval + character-similarity merge relations using its
  own LCS implementation and mirrored thresholds;
* sentence-level repeat/deletion correspondence;
* proportional per-sentence timestamp boundaries inside truth segment ranges;

and then compares a pipeline result against those recomputed expectations,
reporting boundary/timestamp deviation distributions and hard acceptance
checks.  It is the independent basis for separating segmentation errors from
merge/dedup errors.
"""

from __future__ import annotations

import math
import re
from typing import Any

REF_SAMPLE_RATE = 16000
REF_MERGE_GAP_MAX_MS = 600.0
REF_MERGE_SIM_MIN = 0.55
REF_DEDUP_SIM_MIN = 0.80
REF_DEDUP_MIN_CHARS = 6

_WORD_RE = re.compile(r"[^\w]", re.UNICODE)


def ref_normalize(text: str) -> str:
    return _WORD_RE.sub("", text or "")


def lcs_char_ratio(a: str, b: str) -> float:
    """Independent character-level LCS ratio (own DP, no difflib)."""
    na, nb = ref_normalize(a), ref_normalize(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    prev = [0] * (len(nb) + 1)
    for ca in na:
        cur = [0] * (len(nb) + 1)
        for j, cb in enumerate(nb, start=1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
            else:
                cur[j] = max(prev[j], cur[j - 1])
        prev = cur
    lcs_len = prev[-1]
    return 2.0 * lcs_len / (len(na) + len(nb))


def distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0, "min": None, "p25": None, "median": None,
            "p75": None, "p95": None, "max": None, "mean": None,
            "histogram_ms": {},
        }
    ordered = sorted(float(v) for v in values)

    def quantile(q: float) -> float:
        pos = q * (len(ordered) - 1)
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        if lo == hi:
            return ordered[lo]
        return ordered[lo] * (hi - pos) + ordered[hi] * (pos - lo)

    bins = [0, 5, 10, 20, 50, 100, 200, 10 ** 9]
    labels = ["0-5", "5-10", "10-20", "20-50", "50-100", "100-200", ">200"]
    hist = {label: 0 for label in labels}
    for value in ordered:
        placed = False
        for i in range(len(bins) - 1):
            if bins[i] <= value < bins[i + 1]:
                hist[labels[i]] += 1
                placed = True
                break
        if not placed:
            hist[labels[-1]] += 1
    return {
        "count": len(ordered),
        "min": round(ordered[0], 3),
        "p25": round(quantile(0.25), 3),
        "median": round(quantile(0.5), 3),
        "p75": round(quantile(0.75), 3),
        "p95": round(quantile(0.95), 3),
        "max": round(ordered[-1], 3),
        "mean": round(sum(ordered) / len(ordered), 3),
        "histogram_ms": hist,
    }


def recompute_reference(truth: dict[str, Any]) -> dict[str, Any]:
    """Re-derive expected merge/dedup/timestamp structure from truth only."""
    segments = truth["segments"]
    gap_max_samples = int(round(REF_MERGE_GAP_MAX_MS * REF_SAMPLE_RATE / 1000.0))

    adjacent_relations: list[dict[str, Any]] = []
    for i in range(len(segments) - 1):
        left, right = segments[i], segments[i + 1]
        gap = int(right["start_sample"] - left["end_sample"])
        sim = lcs_char_ratio(left["text"], right["text"])
        expected_merge = gap <= gap_max_samples and sim >= REF_MERGE_SIM_MIN
        adjacent_relations.append(
            {
                "seg_id_a": left["seg_id"],
                "seg_id_b": right["seg_id"],
                "gap_samples": gap,
                "gap_ms": round(gap * 1000.0 / REF_SAMPLE_RATE, 3),
                "similarity_lcs": round(sim, 6),
                "expected_merge": bool(expected_merge),
            }
        )

    kept: list[dict[str, Any]] = []
    expected_dedup: list[dict[str, Any]] = []
    for seg in segments:
        for sent in seg.get("sentences", []):
            text = sent["text"]
            norm = ref_normalize(text)
            match = None
            if len(norm) >= REF_DEDUP_MIN_CHARS:
                for kept_sent in kept:
                    sim = lcs_char_ratio(text, kept_sent["text"])
                    if sim >= REF_DEDUP_SIM_MIN and (
                        match is None or sim > match["similarity"]
                    ):
                        match = {
                            "similarity": round(sim, 6),
                            "kept_seg_id": kept_sent["seg_id"],
                            "kept_text": kept_sent["text"],
                        }
            if match is not None:
                expected_dedup.append(
                    {
                        "deleted_seg_id": seg["seg_id"],
                        "deleted_text": text,
                        "kept_seg_id": match["kept_seg_id"],
                        "kept_text": match["kept_text"],
                        "similarity_lcs": match["similarity"],
                    }
                )
            else:
                kept.append(
                    {
                        "seg_id": seg["seg_id"],
                        "sent_index": sent.get("sent_index", 1),
                        "text": text,
                        "char_count": len(norm),
                        "art_start_sample": sent.get("start_sample"),
                        "art_end_sample": sent.get("end_sample"),
                    }
                )

    expected_sentences: list[dict[str, Any]] = []
    kept_by_seg: dict[int, list[dict[str, Any]]] = {}
    for item in kept:
        kept_by_seg.setdefault(item["seg_id"], []).append(item)
    for seg in segments:
        seg_kept = kept_by_seg.get(seg["seg_id"], [])
        if not seg_kept:
            continue
        seg_start, seg_end = int(seg["start_sample"]), int(seg["end_sample"])
        span = seg_end - seg_start
        weights = [max(1, item["char_count"]) for item in seg_kept]
        total_weight = sum(weights)
        cumulative = 0
        for item, weight in zip(seg_kept, weights):
            before, after = cumulative, cumulative + weight
            ref_start = seg_start + int(round(span * before / total_weight))
            ref_end = seg_start + int(round(span * after / total_weight))
            expected_sentences.append(
                {
                    "seg_id": item["seg_id"],
                    "sent_index": item["sent_index"],
                    "text": item["text"],
                    "ref_start_sample": ref_start,
                    "ref_end_sample": ref_end,
                    "ref_start_ms": round(ref_start * 1000.0 / REF_SAMPLE_RATE, 3),
                    "ref_end_ms": round(ref_end * 1000.0 / REF_SAMPLE_RATE, 3),
                    "art_start_sample": item["art_start_sample"],
                    "art_end_sample": item["art_end_sample"],
                }
            )
            cumulative = after

    return {
        "thresholds": {
            "merge_gap_max_ms": REF_MERGE_GAP_MAX_MS,
            "merge_sim_min": REF_MERGE_SIM_MIN,
            "dedup_sim_min": REF_DEDUP_SIM_MIN,
            "dedup_min_chars": REF_DEDUP_MIN_CHARS,
        },
        "adjacent_relations": adjacent_relations,
        "expected_merge_pairs": [
            (r["seg_id_a"], r["seg_id_b"])
            for r in adjacent_relations
            if r["expected_merge"]
        ],
        "expected_dedup": expected_dedup,
        "expected_kept_sentences": kept,
        "expected_sentences": expected_sentences,
    }


def _ms(samples: float) -> float:
    return samples * 1000.0 / REF_SAMPLE_RATE


def compare_pipeline(truth: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Compare a pipeline result against truth + independent recomputation."""
    ref = recompute_reference(truth)
    truth_segs = truth["segments"]
    det_segs = result.get("segments", [])
    sr = int(result.get("sample_rate", REF_SAMPLE_RATE))

    # ---- Segmentation boundary comparison (order-preserving pairing) ----
    seg_start_err: list[float] = []
    seg_end_err: list[float] = []
    seg_rows: list[dict[str, Any]] = []
    paired = min(len(truth_segs), len(det_segs))
    for i in range(paired):
        t = truth_segs[i]
        d = det_segs[i]
        start_err = _ms(int(d["start_sample"]) - int(t["start_sample"]))
        end_err = _ms(int(d["end_sample"]) - int(t["end_sample"]))
        seg_start_err.append(abs(start_err))
        seg_end_err.append(abs(end_err))
        seg_rows.append(
            {
                "truth_seg_id": t["seg_id"],
                "detected_seg_id": d["seg_id"],
                "truth_start_ms": t["start_ms"],
                "detected_start_ms": d.get("start_ms"),
                "start_err_ms": round(start_err, 3),
                "truth_end_ms": t["end_ms"],
                "detected_end_ms": d.get("end_ms"),
                "end_err_ms": round(end_err, 3),
            }
        )
    segmentation = {
        "truth_segment_count": len(truth_segs),
        "detected_segment_count": len(det_segs),
        "paired_count": paired,
        "unmatched_truth": [s["seg_id"] for s in truth_segs[paired:]],
        "unmatched_detected": [s["seg_id"] for s in det_segs[paired:]],
        "start_abs_err_ms_distribution": distribution(seg_start_err),
        "end_abs_err_ms_distribution": distribution(seg_end_err),
        "per_segment": seg_rows,
    }

    # ---- Transcription text comparison against embedded truth ----
    text_mismatches: list[dict[str, Any]] = []
    text_exact = 0
    for t, d in zip(truth_segs, det_segs):
        truth_norm = ref_normalize(t["text"])
        det_norm = ref_normalize(d.get("transcript_text", ""))
        if truth_norm == det_norm:
            text_exact += 1
        else:
            text_mismatches.append(
                {
                    "seg_id": t["seg_id"],
                    "truth_text": t["text"],
                    "decoded_text": d.get("transcript_text"),
                    "similarity_lcs": round(
                        lcs_char_ratio(t["text"], d.get("transcript_text", "")), 6
                    ),
                }
            )
    transcription = {
        "exact_segment_text_count": text_exact,
        "compared_segment_count": paired,
        "mismatches": text_mismatches,
    }

    # ---- Merge / dedup relation comparison ----
    events = result.get("merge_log", [])
    pipeline_merge_pairs = sorted(
        (e["seg_id_a"], e["seg_id_b"])
        for e in events
        if e.get("event_kind") == "merge" and e.get("accepted")
    )
    expected_merge_pairs = sorted(ref["expected_merge_pairs"])

    pipeline_dedup = {
        (int(e["deleted_seg_id"]), int(e["kept_seg_id"])): e
        for e in events
        if e.get("event_kind") == "dedup"
    }
    truth_repeat_pairs = [
        (int(p["deleted_seg_id"]), int(p["kept_seg_id"]), p["pair_id"],
         p["relation"])
        for p in truth.get("repeat_pairs", [])
    ]
    recovered_pairs = []
    missing_pairs = []
    for deleted, kept, pair_id, relation in truth_repeat_pairs:
        hit = pipeline_dedup.get((deleted, kept))
        if hit is not None:
            recovered_pairs.append(
                {
                    "pair_id": pair_id,
                    "relation": relation,
                    "deleted_seg_id": deleted,
                    "kept_seg_id": kept,
                    "pipeline_similarity": hit.get("similarity"),
                }
            )
        else:
            missing_pairs.append(
                {
                    "pair_id": pair_id,
                    "relation": relation,
                    "deleted_seg_id": deleted,
                    "kept_seg_id": kept,
                }
            )
    extra_dedup = [
        {"deleted_seg_id": k[0], "kept_seg_id": k[1],
         "similarity": v.get("similarity")}
        for k, v in pipeline_dedup.items()
        if (k[0], k[1]) not in {(p[0], p[1]) for p in truth_repeat_pairs}
    ]

    pipeline_kept_texts = [
        ref_normalize(s["text"]) for s in result.get("sentences", [])
    ]
    expected_kept_texts = [
        ref_normalize(s["text"]) for s in ref["expected_kept_sentences"]
    ]
    # The pipeline may emit one sentence per source sentence; compare order.
    sequence_mismatches = []
    for i, expected_text in enumerate(expected_kept_texts):
        actual = pipeline_kept_texts[i] if i < len(pipeline_kept_texts) else None
        if actual != expected_text:
            sequence_mismatches.append(
                {
                    "index": i,
                    "expected": next(
                        (s["text"] for s in ref["expected_kept_sentences"]
                         if ref_normalize(s["text"]) == expected_text),
                        expected_text,
                    ),
                    "actual": (
                        result["sentences"][i]["text"]
                        if i < len(result.get("sentences", []))
                        else None
                    ),
                }
            )
    merge_dedup = {
        "expected_adjacent_merge_pairs": expected_merge_pairs,
        "pipeline_adjacent_merge_pairs": pipeline_merge_pairs,
        "merge_pairs_missing": sorted(
            set(expected_merge_pairs) - set(pipeline_merge_pairs)
        ),
        "merge_pairs_extra": sorted(
            set(pipeline_merge_pairs) - set(expected_merge_pairs)
        ),
        "truth_repeat_pairs": truth_repeat_pairs,
        "recovered_repeat_pairs": recovered_pairs,
        "missing_repeat_pairs": missing_pairs,
        "extra_dedup_events": extra_dedup,
        "expected_kept_sentence_count": len(expected_kept_texts),
        "pipeline_kept_sentence_count": len(pipeline_kept_texts),
        "kept_text_sequence_match": pipeline_kept_texts == expected_kept_texts,
        "sequence_mismatches": sequence_mismatches,
        "reference_dedup_relations": ref["expected_dedup"],
    }

    # ---- Timestamp alignment and out-of-bounds checks ----
    det_seg_by_id = {int(s["seg_id"]): s for s in det_segs}
    truth_seg_by_id = {int(s["seg_id"]): s for s in truth_segs}
    ref_by_text = {s["text"]: s for s in ref["expected_sentences"]}

    vs_ref_start: list[float] = []
    vs_ref_end: list[float] = []
    vs_art_start: list[float] = []
    vs_art_end: list[float] = []
    oob_detected: list[dict[str, Any]] = []
    oob_truth: list[dict[str, Any]] = []
    clip_samples_total = 0
    ts_rows: list[dict[str, Any]] = []
    prev_end_ms = -1
    monotonic = True
    overlap_count = 0
    for sent in result.get("sentences", []):
        sid = sent["sentence_id"]
        seg_id = int(sent["seg_id"])
        ds = det_seg_by_id.get(seg_id)
        ts = truth_seg_by_id.get(seg_id)
        s_start, s_end = int(sent["start_sample"]), int(sent["end_sample"])
        clip_samples_total += int(sent.get("clip_samples", 0))

        if ds is not None and (
            s_start < int(ds["start_sample"]) or s_end > int(ds["end_sample"])
        ):
            oob_detected.append(
                {"sentence_id": sid, "seg_id": seg_id,
                 "sentence_range": [s_start, s_end],
                 "segment_range": [ds["start_sample"], ds["end_sample"]]}
            )
        if ts is not None:
            overflow_before = max(0, int(ts["start_sample"]) - s_start)
            overflow_after = max(0, s_end - int(ts["end_sample"]))
            if overflow_before or overflow_after:
                oob_truth.append(
                    {"sentence_id": sid, "seg_id": seg_id,
                     "overflow_samples": overflow_before + overflow_after,
                     "overflow_ms": round(_ms(overflow_before + overflow_after), 3)}
                )

        start_ms = int(sent["start_ms"])
        end_ms = int(sent["end_ms"])
        if start_ms < prev_end_ms:
            monotonic = False
            overlap_count += 1
        prev_end_ms = end_ms

        ref_sent = ref_by_text.get(sent["text"])
        row = {
            "sentence_id": sid, "seg_id": seg_id, "text": sent["text"],
            "pipeline_start_ms": start_ms, "pipeline_end_ms": end_ms,
            "clip_samples": int(sent.get("clip_samples", 0)),
        }
        if ref_sent is not None:
            d_start = abs(start_ms - ref_sent["ref_start_ms"])
            d_end = abs(end_ms - ref_sent["ref_end_ms"])
            vs_ref_start.append(d_start)
            vs_ref_end.append(d_end)
            row["ref_start_ms"] = ref_sent["ref_start_ms"]
            row["ref_end_ms"] = ref_sent["ref_end_ms"]
            row["start_vs_ref_ms"] = round(d_start, 3)
            row["end_vs_ref_ms"] = round(d_end, 3)
            if ref_sent.get("art_start_sample") is not None:
                a_start = abs(_ms(s_start - int(ref_sent["art_start_sample"])))
                a_end = abs(_ms(s_end - int(ref_sent["art_end_sample"])))
                vs_art_start.append(a_start)
                vs_art_end.append(a_end)
                row["start_vs_articulation_ms"] = round(a_start, 3)
                row["end_vs_articulation_ms"] = round(a_end, 3)
        ts_rows.append(row)

    timestamps = {
        "start_vs_reference_ms_distribution": distribution(vs_ref_start),
        "end_vs_reference_ms_distribution": distribution(vs_ref_end),
        "start_vs_articulation_ms_distribution": distribution(vs_art_start),
        "end_vs_articulation_ms_distribution": distribution(vs_art_end),
        "out_of_bounds_against_detected_segments": oob_detected,
        "out_of_bounds_against_truth_segments": oob_truth,
        "total_clip_samples": clip_samples_total,
        "total_clip_ms": round(_ms(clip_samples_total), 3),
        "monotonic_nonoverlap_ms": bool(monotonic),
        "ms_overlap_count": overlap_count,
        "per_sentence": ts_rows,
    }

    boundary_max = max(
        segmentation["start_abs_err_ms_distribution"]["max"] or 0.0,
        segmentation["end_abs_err_ms_distribution"]["max"] or 0.0,
    )

    checks = {
        "segment_count_matches_truth": len(truth_segs) == len(det_segs),
        "segment_boundary_within_50ms_max": bool(boundary_max <= 50.0),
        "all_segment_texts_decoded_exact": text_exact == paired
        and len(text_mismatches) == 0,
        "adjacent_merge_pairs_match_reference":
            not merge_dedup["merge_pairs_missing"]
            and not merge_dedup["merge_pairs_extra"],
        "all_truth_repeat_pairs_recovered": not missing_pairs,
        "no_extra_dedup_events": not extra_dedup,
        "kept_text_sequence_matches_reference":
            merge_dedup["kept_text_sequence_match"],
        "no_timestamp_out_of_bounds_vs_detected": not oob_detected,
        "timestamps_monotonic_nonoverlap": monotonic,
    }
    overall = all(checks.values())

    return {
        "format": "excav-record-reference-report/1",
        "batch_id": truth["batch_id"],
        "kind": truth.get("kind"),
        "seed": truth.get("seed"),
        "independent_reference": {
            "implementation": "excav_record.reference (own LCS + truth-only recompute)",
            "thresholds": ref["thresholds"],
        },
        "segmentation": segmentation,
        "transcription": transcription,
        "merge_dedup": merge_dedup,
        "timestamps": timestamps,
        "checks": checks,
        "overall_pass": bool(overall),
        "deviation_summary": {
            "segment_start_abs_err_ms": segmentation[
                "start_abs_err_ms_distribution"],
            "segment_end_abs_err_ms": segmentation[
                "end_abs_err_ms_distribution"],
            "sentence_start_vs_ref_ms": timestamps[
                "start_vs_reference_ms_distribution"],
            "sentence_end_vs_ref_ms": timestamps[
                "end_vs_reference_ms_distribution"],
            "sentence_start_vs_articulation_ms": timestamps[
                "start_vs_articulation_ms_distribution"],
            "sentence_end_vs_articulation_ms": timestamps[
                "end_vs_articulation_ms_distribution"],
        },
    }
