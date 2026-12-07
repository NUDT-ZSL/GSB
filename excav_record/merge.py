"""Time-ordered adjacent merging and cross-segment duplicate removal.

Adjacent segments are merged only when BOTH conditions hold:

* the sample gap between the two detected segments is within
  ``MergeConfig.merge_gap_max_samples``;
* the character-level similarity of their transcribed texts is at least
  ``MergeConfig.merge_sim_min``.

After grouping, a chronological sentence sweep removes repeated verbal
instructions: the first occurrence is kept and every later near-duplicate is
logged together with its original source segment number.  Short conversational
acks below ``dedup_min_chars`` are never treated as repeated instructions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import MergeConfig, PipelineConfig
from .textkit import char_similarity, normalize_text


@dataclass
class MergeOutcome:
    groups: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)


def _gap_ms(gap_samples: int, sample_rate: int) -> float:
    return round(gap_samples * 1000.0 / sample_rate, 3)


def merge_segments(
    segments: list[dict], config: PipelineConfig
) -> MergeOutcome:
    mc: MergeConfig = config.merge
    sample_rate = config.sample_rate
    gap_max = mc.merge_gap_max_samples
    outcome = MergeOutcome()
    events = outcome.events

    groups: list[dict] = []

    for idx, seg in enumerate(segments):
        if idx == 0:
            groups.append(
                {"group_index": len(groups), "seg_ids": [seg["seg_id"]], "segs": [seg]}
            )
            continue

        prev = segments[idx - 1]
        gap_samples = int(seg["start_sample"] - prev["end_sample"])
        similarity = char_similarity(
            prev.get("transcript_text", ""), seg.get("transcript_text", "")
        )
        accepted = gap_samples <= gap_max and similarity >= mc.merge_sim_min

        pair_event = {
            "event_kind": "adjacent_pair",
            "time_order": seg["seg_id"],
            "accepted": bool(accepted),
            "seg_id_a": prev["seg_id"],
            "seg_id_b": seg["seg_id"],
            "gap_samples": gap_samples,
            "gap_ms": _gap_ms(gap_samples, sample_rate),
            "similarity": round(similarity, 6),
            "sim_threshold": mc.merge_sim_min,
            "gap_threshold_samples": gap_max,
            "gap_threshold_ms": mc.merge_gap_max_ms,
            "rule": (
                f"gap {gap_samples} samples (<= {gap_max}) "
                f"AND char-sim {similarity:.4f} (>= {mc.merge_sim_min})"
            ),
            "reason": "merged" if accepted else "not_merged",
        }
        events.append(pair_event)

        if accepted:
            groups[-1]["seg_ids"].append(seg["seg_id"])
            groups[-1]["segs"].append(seg)
            events.append(
                {
                    "event_kind": "merge",
                    "time_order": seg["seg_id"],
                    "accepted": True,
                    "group_index": groups[-1]["group_index"],
                    "seg_id_a": prev["seg_id"],
                    "seg_id_b": seg["seg_id"],
                    "seg_ids": list(groups[-1]["seg_ids"]),
                    "gap_samples": gap_samples,
                    "gap_ms": _gap_ms(gap_samples, sample_rate),
                    "similarity": round(similarity, 6),
                    "sim_threshold": mc.merge_sim_min,
                    "gap_threshold_samples": gap_max,
                    "reason": "adjacent segments satisfy interval and similarity gates",
                }
            )
        else:
            groups.append(
                {"group_index": len(groups), "seg_ids": [seg["seg_id"]], "segs": [seg]}
            )

    # Chronological sentence dedup with full provenance.
    kept: list[dict] = []
    sentence_counter = 0
    for group in groups:
        paragraph_id = f"P{group['group_index'] + 1:02d}"
        kept_sentences: list[dict] = []
        for seg in group["segs"]:
            for sent_index, sent in enumerate(seg.get("sentences", []), start=1):
                text = sent["text"]
                norm = normalize_text(text)
                match = None
                if len(norm) >= mc.dedup_min_chars:
                    for kept_sent in kept:
                        sim = char_similarity(text, kept_sent["text"])
                        if sim >= mc.dedup_sim_min and (
                            match is None or sim > match["similarity"]
                        ):
                            match = {
                                "similarity": round(sim, 6),
                                "sentence_id": kept_sent["sentence_id"],
                                "seg_id": kept_sent["seg_id"],
                                "text": kept_sent["text"],
                            }
                if match is not None:
                    events.append(
                        {
                            "event_kind": "dedup",
                            "time_order": seg["seg_id"] + sent_index * 0.001,
                            "accepted": True,
                            "paragraph_id": paragraph_id,
                            "sentence_id": None,
                            "kept_sentence_id": match["sentence_id"],
                            "kept_seg_id": match["seg_id"],
                            "deleted_seg_id": seg["seg_id"],
                            "seg_id_a": match["seg_id"],
                            "seg_id_b": seg["seg_id"],
                            "kept_text": match["text"],
                            "deleted_text": text,
                            "similarity": match["similarity"],
                            "sim_threshold": mc.dedup_sim_min,
                            "min_dedup_chars": mc.dedup_min_chars,
                            "reason": (
                                "cross-segment repeated instruction removed; "
                                "first occurrence retained"
                            ),
                        }
                    )
                    continue

                sentence_counter += 1
                record = {
                    "sentence_id": f"S{sentence_counter:04d}",
                    "paragraph_id": paragraph_id,
                    "group_index": group["group_index"],
                    "seg_id": seg["seg_id"],
                    "sent_index_in_seg": sent_index,
                    "text": text,
                    "raw_start_sample": int(sent["start_sample"]),
                    "raw_end_sample": int(sent["end_sample"]),
                    "char_count": int(sent.get("char_count", len(norm))),
                    "decode_mean_score": sent.get("mean_score"),
                    "decode_mean_margin": sent.get("mean_margin"),
                    "decode_min_margin": sent.get("min_margin"),
                    "alternative_text": sent.get("alternative_text"),
                }
                kept.append(record)
                kept_sentences.append(record)
        group["paragraph_id"] = paragraph_id
        group["sentences"] = kept_sentences

    # Canonical chronological event numbering for logs and SQLite.
    events.sort(key=lambda e: (float(e.get("time_order", 0.0)), 0
                               if e["event_kind"] != "dedup" else 1))
    for seq, event in enumerate(events, start=1):
        event["event_seq"] = seq
    outcome.groups = groups
    return outcome


def build_paragraphs(groups: list[dict]) -> list[dict]:
    paragraphs = []
    for group in groups:
        sentences = group.get("sentences", [])
        if not sentences:
            continue
        paragraphs.append(
            {
                "paragraph_id": group["paragraph_id"],
                "seg_ids": list(group["seg_ids"]),
                "text": "".join(sent["text"] for sent in sentences),
                "sentence_ids": [sent["sentence_id"] for sent in sentences],
            }
        )
    return paragraphs
