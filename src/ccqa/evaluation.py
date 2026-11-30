"""依据人工构造脚本的真值标注，计算可重复核验的质量指标。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import FRAME_HOP_MS, SAMPLE_RATE
from .transcribe import TokenEvent
from .vad import VadSegment


@dataclass
class BoundaryStat:
    matched_truth_turns: int
    mean_start_deviation: float
    mean_end_deviation: float
    max_deviation: float


def _intersection(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def boundary_deviation(
    predicted_segments: list[VadSegment], truth_turns: list[dict]
) -> BoundaryStat:
    """对每个真值话轮找时间重叠最大的预测段，统计起止边界偏差（秒）。"""
    start_devs: list[float] = []
    end_devs: list[float] = []
    for turn in truth_turns:
        best = None
        best_overlap = 0.0
        for segment in predicted_segments:
            overlap = _intersection(
                turn["start"], turn["end"], segment.start, segment.end
            )
            if overlap > best_overlap:
                best_overlap = overlap
                best = segment
        if best is None:
            continue
        start_devs.append(abs(best.start - turn["start"]))
        end_devs.append(abs(best.end - turn["end"]))
    if not start_devs:
        return BoundaryStat(0, 0.0, 0.0, 0.0)
    return BoundaryStat(
        matched_truth_turns=len(start_devs),
        mean_start_deviation=float(np.mean(start_devs)),
        mean_end_deviation=float(np.mean(end_devs)),
        max_deviation=float(max(max(start_devs), max(end_devs))),
    )


def speaker_overlap_rate(
    predicted_segments: list[VadSegment],
    predicted_speakers: list[str],
    truth_turns: list[dict],
    duration: float,
) -> dict:
    """帧级说话人重叠率：在语音帧上比较预测角色与真值角色。

    返回语音帧覆盖率、说话人正确率（即帧级重叠率）与混淆矩阵。
    """
    hop = int(SAMPLE_RATE * FRAME_HOP_MS / 1000)
    frame_count = int(duration * SAMPLE_RATE / hop) + 1
    truth_labels = np.full(frame_count, "", dtype=object)
    pred_labels = np.full(frame_count, "", dtype=object)

    for turn in truth_turns:
        a = int(turn["start"] * SAMPLE_RATE / hop)
        b = int(turn["end"] * SAMPLE_RATE / hop)
        truth_labels[a : b + 1] = turn["speaker"]
    for segment, speaker in zip(predicted_segments, predicted_speakers):
        a = int(segment.start * SAMPLE_RATE / hop)
        b = int(segment.end * SAMPLE_RATE / hop)
        pred_labels[a : b + 1] = speaker

    voiced = truth_labels != ""
    if voiced.sum() == 0:
        return {"voiced_frame_coverage": 0.0, "speaker_frame_accuracy": 0.0}
    covered = (pred_labels != "") & voiced
    correct = covered & (pred_labels == truth_labels)
    confusion: dict[str, dict[str, int]] = {}
    for truth_role in ("客服", "客户"):
        confusion[truth_role] = {"客服": 0, "客户": 0, "未覆盖": 0}
        mask = voiced & (truth_labels == truth_role)
        for predicted_role in ("客服", "客户"):
            confusion[truth_role][predicted_role] = int(
                (mask & (pred_labels == predicted_role)).sum()
            )
        confusion[truth_role]["未覆盖"] = int(
            (mask & (pred_labels == "")).sum()
        )
    return {
        "voiced_frame_coverage": round(float(covered.sum() / voiced.sum()), 4),
        "speaker_frame_accuracy": round(float(correct.sum() / voiced.sum()), 4),
        "confusion_matrix": confusion,
    }


def intent_accuracy(result: dict, ground_truth: dict) -> dict:
    predicted = result["intent"]["label"]
    expected = ground_truth["expected_intent"]
    # 客服话术缺失场景：期望为未知意图，系统正确标记低置信即视为处理正确
    correctly_flagged_unknown = (
        expected == "未知意图" and result["intent"]["low_confidence"]
    )
    return {
        "predicted": predicted,
        "expected": expected,
        "correct": predicted == expected or correctly_flagged_unknown,
        "confidence": result["intent"]["confidence"],
        "low_confidence": result["intent"]["low_confidence"],
    }


def slot_metrics(result: dict, ground_truth: dict) -> dict:
    """槽位召回与准确率：以真值 expected_slots 为基准。"""
    predicted_by_name = {slot["name"]: slot for slot in result["slots"]}
    total = 0
    recalled = 0
    exact = 0
    details = []
    for name, expected_values in ground_truth["expected_slots"].items():
        total += 1
        expected_set = (
            set(expected_values)
            if isinstance(expected_values, list)
            else {expected_values}
        )
        predicted_slot = predicted_by_name.get(name)
        predicted_value = predicted_slot["value"] if predicted_slot else None
        if predicted_value is None:
            predicted_set: set[str] = set()
        elif isinstance(predicted_value, list):
            predicted_set = set(predicted_value)
        else:
            predicted_set = {str(predicted_value)}
        hit = expected_set & predicted_set
        if hit:
            recalled += 1
        if expected_set == predicted_set:
            exact += 1
        details.append(
            {
                "slot": name,
                "expected": sorted(expected_set),
                "predicted": sorted(predicted_set),
                "recalled": bool(hit),
                "exact": expected_set == predicted_set,
                "conflict_flagged": bool(
                    predicted_slot and predicted_slot.get("conflict")
                ),
            }
        )
    return {
        "slot_total": total,
        "slot_recall": round(recalled / total, 4) if total else 0.0,
        "slot_exact_accuracy": round(exact / total, 4) if total else 0.0,
        "details": details,
    }


def transcription_accuracy(
    events: list[TokenEvent], ground_truth: dict
) -> dict:
    """词级转写准确率：词与说话人同时正确，且时间中心偏差不超过 0.2s。"""
    truth_tokens = ground_truth["tokens"]
    matched = 0
    speaker_correct = 0
    used = set()
    deviations = []
    for event in events:
        center = (event.start + event.end) / 2
        best_idx = -1
        best_diff = 0.2
        for idx, truth in enumerate(truth_tokens):
            if idx in used or truth["word"] != event.word:
                continue
            truth_center = (truth["start"] + truth["end"]) / 2
            diff = abs(center - truth_center)
            if diff <= best_diff:
                best_diff = diff
                best_idx = idx
        if best_idx >= 0:
            used.add(best_idx)
            matched += 1
            deviations.append(best_diff)
            if truth_tokens[best_idx]["speaker"] == event.speaker:
                speaker_correct += 1
    total = len(truth_tokens)
    return {
        "truth_token_count": total,
        "decoded_token_count": len(events),
        "token_accuracy": round(matched / total, 4) if total else 0.0,
        "token_speaker_accuracy": round(speaker_correct / total, 4)
        if total
        else 0.0,
        "mean_token_time_deviation": round(float(np.mean(deviations)), 4)
        if deviations
        else 0.0,
    }


def low_confidence_fragments(result: dict) -> list[dict]:
    return [
        fragment
        for fragment in result["summary"]
        if fragment.get("needs_review", False)
    ]


def evaluate_call(result: dict, ground_truth: dict) -> dict:
    predicted_segments = [
        VadSegment(
            start=item["start"],
            end=item["end"],
            start_sample=int(item["start"] * SAMPLE_RATE),
            end_sample=int(item["end"] * SAMPLE_RATE),
        )
        for item in result["segments"]
    ]
    predicted_speakers = [item["speaker"] for item in result["segments"]]
    boundary = boundary_deviation(predicted_segments, ground_truth["turns"])
    overlap = speaker_overlap_rate(
        predicted_segments,
        predicted_speakers,
        ground_truth["turns"],
        ground_truth["duration"],
    )
    events = [
        TokenEvent(
            word=item["word"],
            word_id=-1,
            speaker=segment["speaker"],
            start=item["start"],
            end=item["end"],
            overlap=item["overlap"],
        )
        for segment in result["segments"]
        for item in segment["token_boundaries"]
    ]
    return {
        "call_id": ground_truth["call_id"],
        "processing_mode": result["processing_mode"],
        "cross_chunk_speaker_consistency": cross_chunk_consistency(
            result, ground_truth
        ),
        "boundary": {
            "matched_truth_turns": boundary.matched_truth_turns,
            "mean_start_deviation_seconds": round(
                boundary.mean_start_deviation, 4
            ),
            "mean_end_deviation_seconds": round(boundary.mean_end_deviation, 4),
            "max_deviation_seconds": round(boundary.max_deviation, 4),
        },
        "speaker_diarization": overlap,
        "transcription": transcription_accuracy(events, ground_truth),
        "intent": intent_accuracy(result, ground_truth),
        "slots": slot_metrics(result, ground_truth),
        "low_confidence_fragments": low_confidence_fragments(result),
    }


def cross_chunk_consistency(result: dict, ground_truth: dict) -> dict:
    """长通话跨分段说话人一致性。

    统计每个预测段中心点落在哪个真值话轮内，比较说话人是否一致；
    流式处理要求该指标在整通范围内保持稳定，不随分块边界翻转。
    """
    if result["processing_mode"] != "streaming":
        return {"applicable": False, "segment_consistency": 1.0}
    total = 0
    consistent = 0
    flips: list[dict] = []
    for segment in result["segments"]:
        center = (segment["start"] + segment["end"]) / 2
        truth_turn = next(
            (
                turn
                for turn in ground_truth["turns"]
                if turn["start"] <= center <= turn["end"]
            ),
            None,
        )
        if truth_turn is None:
            continue
        total += 1
        if truth_turn["speaker"] == segment["speaker"]:
            consistent += 1
        else:
            flips.append(
                {
                    "at": round(center, 3),
                    "predicted": segment["speaker"],
                    "expected": truth_turn["speaker"],
                }
            )
    return {
        "applicable": True,
        "segment_consistency": round(consistent / total, 4) if total else 0.0,
        "evaluated_segments": total,
        "speaker_flips": flips,
    }
