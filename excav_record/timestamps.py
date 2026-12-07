"""Per-sentence timestamp backfill, segment-boundary clipping and ordering."""

from __future__ import annotations

import math

from .config import PipelineConfig
from .textkit import ms_to_clock


def _floor_ms(samples: int, sample_rate: int) -> int:
    return int(math.floor(samples * 1000.0 / sample_rate))


def _ceil_ms(samples: int, sample_rate: int) -> int:
    return int(math.ceil(samples * 1000.0 / sample_rate))


def assign_timestamps(
    groups: list[dict],
    segments: list[dict],
    config: PipelineConfig,
) -> list[dict]:
    """Clip decoded sentence intervals to source segment ranges.

    Raw intervals come from syllable-burst timing in the audio.  Any part
    crossing the detected source-segment boundary is clipped and the clip
    amount (samples and ms) is recorded on the sentence and as a log event.
    A final millisecond sweep guarantees strictly non-decreasing starts and
    adjacent non-overlapping intervals.
    """
    sample_rate = config.sample_rate
    seg_by_id = {seg["seg_id"]: seg for seg in segments}
    clip_events: list[dict] = []
    ordered_sentences: list[dict] = []

    for group in groups:
        for sent in group.get("sentences", []):
            seg = seg_by_id[sent["seg_id"]]
            seg_start = int(seg["start_sample"])
            seg_end = int(seg["end_sample"])
            raw_start = int(sent["raw_start_sample"])
            raw_end = int(sent["raw_end_sample"])

            clip_start = max(0, seg_start - raw_start)
            clip_end = max(0, raw_end - seg_end)
            clipped_start = max(raw_start, seg_start)
            clipped_end = min(raw_end, seg_end)
            fallback = False
            if clipped_end <= clipped_start:
                # Degenerate decoder timing: fall back to the whole source
                # segment so the sentence always has a valid in-bound span.
                clipped_start, clipped_end = seg_start, seg_end
                clip_start = clip_end = 0
                fallback = True

            clip_samples = clip_start + clip_end
            sent.update(
                {
                    "start_sample": int(clipped_start),
                    "end_sample": int(clipped_end),
                    "raw_start_sample": raw_start,
                    "raw_end_sample": raw_end,
                    "clip_start_samples": int(clip_start),
                    "clip_end_samples": int(clip_end),
                    "clip_samples": int(clip_samples),
                    "clip_ms": round(clip_samples * 1000.0 / sample_rate, 3),
                    "timestamp_fallback": fallback,
                }
            )
            ordered_sentences.append(sent)

            if clip_samples > 0 or fallback:
                clip_events.append(
                    {
                        "event_kind": "timestamp_clip",
                        "time_order": sent["seg_id"] + sent.get(
                            "sent_index_in_seg", 1
                        )
                        * 0.001,
                        "accepted": True,
                        "sentence_id": sent["sentence_id"],
                        "seg_id": sent["seg_id"],
                        "seg_id_a": sent["seg_id"],
                        "seg_id_b": None,
                        "raw_start_sample": raw_start,
                        "raw_end_sample": raw_end,
                        "segment_start_sample": seg_start,
                        "segment_end_sample": seg_end,
                        "clip_start_samples": int(clip_start),
                        "clip_end_samples": int(clip_end),
                        "clip_samples": int(clip_samples),
                        "clip_ms": round(clip_samples * 1000.0 / sample_rate, 3),
                        "reason": (
                            "sentence interval clipped to source segment boundary"
                            if clip_samples > 0
                            else "degenerate timing fell back to segment span"
                        ),
                    }
                )

    prev_end_ms = -1
    for sent in ordered_sentences:
        start_ms = _floor_ms(sent["start_sample"], sample_rate)
        end_ms = _ceil_ms(sent["end_sample"], sample_rate)
        if end_ms <= start_ms:
            end_ms = start_ms + config.timestamp.min_sentence_ms + 1
        ms_snap_adjust = 0
        if start_ms < prev_end_ms:
            ms_snap_adjust = prev_end_ms - start_ms
            start_ms = prev_end_ms
        sent["start_ms"] = int(start_ms)
        sent["end_ms"] = int(end_ms)
        sent["ms_snap_adjust_ms"] = int(ms_snap_adjust)
        prev_end_ms = end_ms

    return clip_events


def renumber_events(events: list[dict]) -> None:
    events.sort(
        key=lambda e: (
            float(e.get("time_order", 0.0)),
            0 if e.get("event_kind") in ("adjacent_pair", "merge") else 1,
        )
    )
    for seq, event in enumerate(events, start=1):
        event["event_seq"] = seq


def render_timed_transcript(groups: list[dict], sample_rate: int) -> str:
    """Render the complete transcript with millisecond sentence timestamps."""
    lines: list[str] = []
    for group in groups:
        if not group.get("sentences"):
            # A group whose sentences were all removed as duplicates has no
            # surviving transcript lines; the removal is audited in merge_log.
            continue
        seg_ids = ",".join(str(sid) for sid in group["seg_ids"])
        lines.append(f"# 段落 {group['paragraph_id']} | 来源段号 [{seg_ids}]")
        for sent in group.get("sentences", []):
            start_clock = ms_to_clock(int(sent["start_ms"]))
            end_clock = ms_to_clock(int(sent["end_ms"]))
            sample_clock = (
                f"(samples {sent['start_sample']}->{sent['end_sample']})"
            )
            clip_note = ""
            if sent.get("clip_samples", 0):
                clip_note = f"  [裁剪 {sent['clip_ms']} ms]"
            lines.append(
                f"[{start_clock} --> {end_clock}] {sent['sentence_id']} "
                f"[seg {sent['seg_id']}] {sent['text']} {sample_clock}{clip_note}"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
