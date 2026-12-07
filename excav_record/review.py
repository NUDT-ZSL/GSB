"""Build the human review checklist.

Two trigger classes are emitted per the task:

* ``low_confidence_segment``: segment confidence (SNR + spectral flatness)
  below the configured threshold; the raw candidate text is retained.
* ``noise_ambiguity_sentence``: a sentence whose acoustic decoding margin is
  small and/or whose source segment has noise-like spectrum; runner-up
  candidate text and concrete checking points are attached.
"""

from __future__ import annotations

from .config import PipelineConfig


def _check_points(seg: dict, sent: dict | None) -> str:
    points = [
        "回放该时间区间的原始录音，核对地层编号、探方号与层位名称",
        "核对数字、坐标与器物编号（如 H1/H2/H3、T0102/T0305）",
        "结合上下文地层描述确认专有名词与量词",
    ]
    if seg.get("noise_profile") == "site" or seg.get("flatness", 0) >= 0.20:
        points.insert(0, "背景施工/环境噪声较强，建议佩戴耳机复听并对照合成真值要点")
    if sent is not None and sent.get("ambiguous_char_positions"):
        positions = sent["ambiguous_char_positions"]
        points.append(
            "低置信字符位置（句内序号）: " + ",".join(str(p + 1) for p in positions)
        )
    return "；".join(points)


def build_review_items(
    segments: list[dict], groups: list[dict], config: PipelineConfig,
    batch_id: str,
) -> list[dict]:
    tc = config.transcribe
    items: list[dict] = []
    review_seq = 0

    sentence_by_seg: dict[int, list[dict]] = {}
    for group in groups:
        for sent in group.get("sentences", []):
            sentence_by_seg.setdefault(sent["seg_id"], []).append(sent)

    for seg in segments:
        seg_id = seg["seg_id"]
        seg_sents = sentence_by_seg.get(seg_id, [])

        if seg.get("needs_review") or seg.get("confidence", 1.0) < tc.conf_low_threshold:
            review_seq += 1
            items.append(
                {
                    "review_id": f"RV-{batch_id[:8]}-{review_seq:03d}",
                    "batch_id": batch_id,
                    "seg_id": seg_id,
                    "sentence_id": None,
                    "start_sample": seg["start_sample"],
                    "end_sample": seg["end_sample"],
                    "start_ms": seg["start_ms"],
                    "end_ms": seg["end_ms"],
                    "trigger_reason": "low_confidence_segment",
                    "confidence": seg.get("confidence"),
                    "snr_db": seg.get("snr_db"),
                    "flatness": seg.get("flatness"),
                    "decode_margin": seg.get("decode_mean_margin"),
                    "candidate_text": seg.get("candidate_text", seg.get("transcript_text")),
                    "alternative_text": seg.get("alternative_text"),
                    "suggested_check": _check_points(seg, seg_sents[0] if seg_sents else None),
                    "detail": {
                        "threshold": tc.conf_low_threshold,
                        "speaker_guess": seg.get("speaker_guess"),
                        "f0_hz": seg.get("f0_hz"),
                        "mean_zcr": seg.get("mean_zcr"),
                        "noise_floor_db": seg.get("noise_floor_db"),
                    },
                }
            )

        for sent in seg_sents:
            ambiguous = (
                seg.get("confidence", 1.0) < tc.conf_low_threshold
                or seg.get("flatness", 0.0) >= tc.flatness_bad - 0.05
                or seg.get("snr_db", 99.0) < tc.snr_bad_db + 3.0
                or sent.get("mean_margin", 1.0) < tc.margin_ambiguous * 1.5
            )
            if not ambiguous:
                continue
            review_seq += 1
            items.append(
                {
                    "review_id": f"RV-{batch_id[:8]}-{review_seq:03d}",
                    "batch_id": batch_id,
                    "seg_id": seg_id,
                    "sentence_id": sent["sentence_id"],
                    "start_sample": sent["start_sample"],
                    "end_sample": sent["end_sample"],
                    "start_ms": sent["start_ms"],
                    "end_ms": sent["end_ms"],
                    "trigger_reason": "noise_ambiguity_sentence",
                    "confidence": seg.get("confidence"),
                    "snr_db": seg.get("snr_db"),
                    "flatness": seg.get("flatness"),
                    "decode_margin": sent.get("decode_min_margin"),
                    "candidate_text": sent["text"],
                    "alternative_text": sent.get("alternative_text"),
                    "suggested_check": _check_points(seg, sent),
                    "detail": {
                        "margin_threshold": tc.margin_ambiguous,
                        "ambiguous_char_positions": sent.get(
                            "ambiguous_char_positions", []
                        ),
                        "decode_mean_score": sent.get("decode_mean_score"),
                    },
                }
            )

    for idx, item in enumerate(items, start=1):
        item["review_id"] = f"RV-{batch_id}-{idx:03d}"
    return items
