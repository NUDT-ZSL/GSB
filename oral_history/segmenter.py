"""Energy-valley subtitle segmentation guided by speaker attribution."""

from __future__ import annotations

import math
from typing import Any


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = fraction * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _frame_energies(
    mono: list[int],
    round_start: int,
    round_end: int,
    frame_size: int,
    hop: int,
) -> tuple[list[float], int]:
    energies: list[float] = []
    count = 0
    position = round_start
    while position < round_end:
        end = min(round_end, position + frame_size)
        values = mono[position:end]
        if values:
            energies.append(sum(float(value) * value for value in values) / len(values))
            count += 1
        if end >= round_end:
            break
        position += hop
    return energies, count


def _runs(active: list[bool], fill_frames: int) -> list[tuple[int, int]]:
    runs: list[list[int]] = []
    for index, is_active in enumerate(active):
        if is_active:
            if not runs or index - runs[-1][1] > fill_frames:
                runs.append([index, index + 1])
            else:
                runs[-1][1] = index + 1
    return [(start, end) for start, end in runs]


def detect_round_fragments(
    mono: list[int],
    sample_rate: int,
    round_record: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    segmentation = config["segmentation"]
    frame_size = max(1, int(round(float(segmentation["frame_ms"]) * sample_rate / 1000.0)))
    hop = max(1, int(round(float(segmentation["hop_ms"]) * sample_rate / 1000.0)))
    fill_frames = max(1, int(round(float(segmentation["dropout_fill_ms"]) / float(segmentation["hop_ms"]))))
    merge_gap = int(round(float(segmentation["merge_gap_ms"]) * sample_rate / 1000.0))
    min_active = int(round(float(segmentation["min_active_ms"]) * sample_rate / 1000.0))
    round_start = int(round_record["start_sample"])
    round_end = int(round_record["end_sample"])
    energies, _ = _frame_energies(mono, round_start, round_end, frame_size, hop)
    if not energies:
        return {
            "round_id": round_record["round_id"],
            "noise_floor": 0.0,
            "peak_energy": 0.0,
            "active_threshold": 0.0,
            "fragments": [],
            "merge_decisions": [],
        }
    noise_floor = _percentile(energies, float(segmentation["noise_percentile"]))
    peak = _percentile(energies, float(segmentation["peak_percentile"]))
    active_threshold = noise_floor + float(segmentation["active_ratio"]) * max(0.0, peak - noise_floor)
    active = [energy >= active_threshold for energy in energies]
    runs = _runs(active, fill_frames)
    raw_fragments: list[dict[str, Any]] = []
    for first_frame, after_last_frame in runs:
        start = round_start + first_frame * hop
        end = min(round_end, round_start + (after_last_frame - 1) * hop + frame_size)
        if end - start < min_active:
            continue
        raw_fragments.append(
            {
                "round_id": round_record["round_id"],
                "speaker": round_record["speaker"],
                "start_sample": start,
                "end_sample": end,
                "frame_start": first_frame,
                "frame_end": after_last_frame,
            }
        )
    fragments: list[dict[str, Any]] = []
    merge_decisions: list[dict[str, Any]] = []
    for fragment in raw_fragments:
        if (
            fragments
            and fragment["speaker"] == fragments[-1]["speaker"]
            and fragment["start_sample"] - fragments[-1]["end_sample"] <= merge_gap
        ):
            gap = fragment["start_sample"] - fragments[-1]["end_sample"]
            gap_frames = (gap // hop) + 1
            gap_energies = energies[
                fragments[-1]["frame_end"]: fragments[-1]["frame_end"] + gap_frames
            ]
            valley = min(gap_energies) if gap_energies else 0.0
            adjacent_peak = max(
                max(energies[fragments[-1]["frame_start"]:fragments[-1]["frame_end"]], default=1.0),
                max(energies[fragment["frame_start"]:fragment["frame_end"]], default=1.0),
            )
            merge_decisions.append(
                {
                    "round_id": round_record["round_id"],
                    "left_start_sample": fragments[-1]["start_sample"],
                    "right_end_sample": fragment["end_sample"],
                    "pause_samples": gap,
                    "pause_ms": round(gap * 1000.0 / sample_rate, 3),
                    "valley_energy": round(valley, 6),
                    "adjacent_peak_energy": round(adjacent_peak, 6),
                    "valley_depth_ratio": round(valley / adjacent_peak if adjacent_peak > 0 else 0.0, 6),
                    "merged": True,
                }
            )
            fragments[-1]["end_sample"] = fragment["end_sample"]
            fragments[-1]["frame_end"] = fragment["frame_end"]
        else:
            if fragments:
                gap = fragment["start_sample"] - fragments[-1]["end_sample"]
                merge_decisions.append(
                    {
                        "round_id": round_record["round_id"],
                        "left_start_sample": fragments[-1]["start_sample"],
                        "right_end_sample": fragment["end_sample"],
                        "pause_samples": gap,
                        "pause_ms": round(gap * 1000.0 / sample_rate, 3),
                        "merged": False,
                        "reason": "speaker_change" if fragment["speaker"] != fragments[-1]["speaker"] else "pause_above_threshold",
                    }
                )
            fragments.append(dict(fragment))
    return {
        "round_id": round_record["round_id"],
        "noise_floor": round(noise_floor, 6),
        "peak_energy": round(peak, 6),
        "active_threshold": round(active_threshold, 6),
        "fragments": fragments,
        "merge_decisions": merge_decisions,
    }


def build_cues(
    mono: list[int],
    sample_rate: int,
    rounds: list[dict[str, Any]],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    round_diagnostics: list[dict[str, Any]] = []
    all_fragments: list[dict[str, Any]] = []
    for round_record in rounds:
        result = detect_round_fragments(mono, sample_rate, round_record, config)
        round_diagnostics.append(result)
        all_fragments.extend(result["fragments"])
    all_fragments.sort(key=lambda item: (item["start_sample"], item["end_sample"]))
    merge_gap = int(round(float(config["segmentation"]["merge_gap_ms"]) * sample_rate / 1000.0))
    cues: list[dict[str, Any]] = []
    for fragment in all_fragments:
        if (
            cues
            and cues[-1]["speaker"] == fragment["speaker"]
            and fragment["start_sample"] - cues[-1]["end_sample"] <= merge_gap
        ):
            cues[-1]["end_sample"] = max(cues[-1]["end_sample"], fragment["end_sample"])
            if fragment["round_id"] not in cues[-1]["round_ids"]:
                cues[-1]["round_ids"].append(fragment["round_id"])
        else:
            cues.append(
                {
                    "cue_id": "",
                    "speaker": fragment["speaker"],
                    "start_sample": fragment["start_sample"],
                    "end_sample": fragment["end_sample"],
                    "round_ids": [fragment["round_id"]],
                }
            )
    for index, cue in enumerate(cues, start=1):
        cue["cue_id"] = f"C{index:03d}"
        cue["duration_samples"] = cue["end_sample"] - cue["start_sample"]
        cue["duration_ms"] = round(cue["duration_samples"] * 1000.0 / sample_rate, 3)
        cue["start_time_sec"] = round(cue["start_sample"] / sample_rate, 6)
        cue["end_time_sec"] = round(cue["end_sample"] / sample_rate, 6)
    return cues, round_diagnostics


def load_truth_cues(truth: dict[str, Any], sample_rate: int) -> list[dict[str, Any]]:
    truth_cues: list[dict[str, Any]] = []
    top_level = truth.get("cues")
    if isinstance(top_level, list):
        for index, cue in enumerate(top_level, start=1):
            start = cue.get("start_sample")
            end = cue.get("end_sample")
            if start is None:
                start = int(round(float(cue.get("start_time_sec", 0.0)) * sample_rate))
            if end is None:
                end = int(round(float(cue.get("end_time_sec", 0.0)) * sample_rate))
            truth_cues.append(
                {
                    "truth_cue_id": cue.get("cue_id", f"T{index:03d}"),
                    "round_id": cue.get("round_id"),
                    "speaker": cue.get("speaker"),
                    "start_sample": int(start),
                    "end_sample": int(end),
                }
            )
        return truth_cues
    for turn in truth.get("turns", []):
        cue = turn.get("cue_truth")
        if not isinstance(cue, dict):
            continue
        truth_cues.append(
            {
                "truth_cue_id": f"T-{turn.get('round_id', len(truth_cues) + 1)}",
                "round_id": turn.get("round_id"),
                "speaker": turn.get("speaker"),
                "start_sample": int(cue["start_sample"]),
                "end_sample": int(cue["end_sample"]),
            }
        )
    truth_cues.sort(key=lambda item: (item["start_sample"], item["end_sample"]))
    return truth_cues
