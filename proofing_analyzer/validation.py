"""Ground-truth verification for stage labels, transitions and change masks."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def _load_json(value: str | Path | dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
    if isinstance(value, dict):
        return value, None
    path = Path(value)
    return json.loads(path.read_text(encoding="utf-8")), path.parent


def _mask_iou(path_a: Path, path_b: Path) -> float | None:
    if not path_a.exists() or not path_b.exists():
        return None
    with Image.open(path_a) as first:
        mask_a = np.asarray(first.convert("L"), dtype=np.uint8) >= 128
    with Image.open(path_b) as second:
        mask_b = np.asarray(second.convert("L"), dtype=np.uint8) >= 128
    if mask_a.shape != mask_b.shape:
        return None
    union = int((mask_a | mask_b).sum())
    if union == 0:
        return 1.0
    return float((mask_a & mask_b).sum()) / union


def _stable_signature(analysis: dict[str, Any]) -> dict[str, Any]:
    signature: dict[str, Any] = {}
    for batch in analysis.get("batches", []):
        frames = []
        for row in batch.get("frames", []):
            frames.append(
                {
                    "frame_index": row.get("frame_index"),
                    "grid_index": row.get("grid_index"),
                    "stage": row.get("stage"),
                    "confidence": round(float(row.get("stage_confidence", 0.0)), 6),
                    "area_ratio": round(float(row.get("area_ratio", 0.0)), 6),
                    "bbox_expansion_rate": round(
                        float(row.get("bbox_expansion_rate", 0.0)), 6
                    ),
                    "texture_roughness": round(
                        float(row.get("texture_roughness", 0.0)), 6
                    ),
                    "needs_review": bool(row.get("needs_review")),
                }
            )
        transitions = [
            {
                "to_stage": item["to_stage"],
                "frame_index": item.get("frame_index"),
                "timestamp": item["timestamp"],
            }
            for item in batch.get("transitions", [])
        ]
        signature[batch["batch_id"]] = {
            "frames": frames,
            "transitions": transitions,
            "reviews": [item.get("frame_index") for item in batch.get("reviews", [])],
        }
    return signature


def verify_analysis(
    analysis: str | Path | dict[str, Any],
    truth: str | Path | dict[str, Any],
    *,
    baseline_analysis: str | Path | dict[str, Any] | None = None,
    transition_tolerance_s: float = 40.0,
) -> dict[str, Any]:
    """Compare one analysis against generator truth and optional repeat baseline."""

    analysis_data, analysis_dir = _load_json(analysis)
    truth_data, truth_dir = _load_json(truth)
    truth_batches: dict[str, dict[str, Any]] = {}
    if "batches" in truth_data and isinstance(truth_data["batches"], list):
        for batch in truth_data["batches"]:
            truth_batches[batch["batch_id"]] = batch
    else:
        truth_batches[str(truth_data["batch_id"])] = truth_data

    batch_reports: list[dict[str, Any]] = []
    all_stage_true: list[str] = []
    all_stage_predicted: list[str] = []
    all_ious: list[float] = []
    all_area_errors: list[float] = []
    all_transition_matches: list[bool] = []
    all_timing_errors: list[float] = []
    for batch in analysis_data.get("batches", []):
        batch_id = batch["batch_id"]
        truth_batch = truth_batches.get(batch_id)
        if truth_batch is None:
            batch_reports.append(
                {
                    "batch_id": batch_id,
                    "error": "truth 中不存在该批次",
                    "passed": False,
                }
            )
            continue
        truth_frames = {
            int(item["frame_index"]): item for item in truth_batch.get("frames", [])
        }
        predicted_frames: dict[int, dict[str, Any]] = {}
        for row in batch.get("frames", []):
            frame_index = row.get("frame_index")
            if frame_index is None:
                continue
            existing = predicted_frames.get(int(frame_index))
            if existing is None or row.get("alignment") == "exact":
                predicted_frames[int(frame_index)] = row

        compared = sorted(set(truth_frames) & set(predicted_frames))
        stage_pairs = [
            (truth_frames[index]["stage_truth"], predicted_frames[index]["stage"])
            for index in compared
        ]
        stage_accuracy = (
            float(np.mean([truth == predicted for truth, predicted in stage_pairs]))
            if stage_pairs
            else 0.0
        )
        all_stage_true.extend(pair[0] for pair in stage_pairs)
        all_stage_predicted.extend(pair[1] for pair in stage_pairs)
        confusion: dict[str, dict[str, int]] = {}
        for truth_label, predicted_label in stage_pairs:
            confusion.setdefault(truth_label, {})
            confusion[truth_label][predicted_label] = (
                confusion[truth_label].get(predicted_label, 0) + 1
            )

        ious: list[float] = []
        area_errors: list[float] = []
        mask_details: list[dict[str, Any]] = []
        for index in compared:
            predicted = predicted_frames[index]
            truth_frame = truth_frames[index]
            area_error = abs(
                float(predicted.get("area_ratio", 0.0))
                - float(truth_frame.get("change_area_ratio", 0.0))
            )
            area_errors.append(area_error)
            predicted_mask_path = None
            if analysis_dir is not None and predicted.get("mask_path"):
                predicted_mask_path = analysis_dir / predicted["mask_path"]
            truth_mask_path = (
                truth_dir / truth_frame["mask_path"]
                if truth_dir is not None and truth_frame.get("mask_path")
                else None
            )
            iou = (
                _mask_iou(predicted_mask_path, truth_mask_path)
                if predicted_mask_path is not None and truth_mask_path is not None
                else None
            )
            if iou is not None:
                ious.append(iou)
            if index in {
                item["frame_index"] for item in truth_batch.get("transitions", [])
            } or iou is None:
                mask_details.append(
                    {
                        "frame_index": index,
                        "mask_iou": iou,
                        "area_error": round(area_error, 6),
                    }
                )
        all_ious.extend(ious)
        all_area_errors.extend(area_errors)

        predicted_transitions = batch.get("transitions", [])
        transition_matches = []
        for expected in truth_batch.get("transitions", []):
            expected_ts = expected["timestamp"]
            expected_frame = int(expected["frame_index"])
            candidates = [
                item
                for item in predicted_transitions
                if item["to_stage"] == expected["to_stage"]
            ]
            if not candidates:
                transition_matches.append(
                    {
                        "expected": expected,
                        "predicted": None,
                        "matched": False,
                    }
                )
                all_transition_matches.append(False)
                continue
            best = min(
                candidates,
                key=lambda item: abs(int(item.get("frame_index") or 0) - expected_frame),
            )
            time_delta = abs(
                _timestamp_delta_seconds(expected_ts, best["timestamp"])
            )
            matched = time_delta <= transition_tolerance_s
            all_transition_matches.append(matched)
            all_timing_errors.append(time_delta)
            transition_matches.append(
                {
                    "expected": expected,
                    "predicted": {
                        "frame_index": best.get("frame_index"),
                        "timestamp": best["timestamp"],
                        "confidence": best.get("confidence"),
                        "condition": best.get("condition"),
                    },
                    "matched": matched,
                    "time_error_s": round(time_delta, 3),
                }
            )
        unexpected = []
        expected_keys = {
            (item["to_stage"], int(item["frame_index"])) for item in truth_batch.get("transitions", [])
        }
        for item in predicted_transitions:
            matched_any = any(
                match.get("predicted")
                and match["predicted"]["frame_index"] == item.get("frame_index")
                and item["to_stage"] == match["expected"]["to_stage"]
                for match in transition_matches
            )
            if not matched_any:
                unexpected.append(
                    {
                        "to_stage": item["to_stage"],
                        "frame_index": item.get("frame_index"),
                        "timestamp": item["timestamp"],
                    }
                )

        mean_iou = float(np.mean(ious)) if ious else 0.0
        mean_area_error = float(np.mean(area_errors)) if area_errors else 0.0
        batch_reports.append(
            {
                "batch_id": batch_id,
                "frames_compared": len(compared),
                "stage_accuracy": round(stage_accuracy, 6),
                "confusion_matrix": confusion,
                "mask_iou_mean": round(mean_iou, 6),
                "mask_iou_min": round(float(np.min(ious)), 6) if ious else 0.0,
                "area_ratio_mae": round(mean_area_error, 6),
                "transition_matches": transition_matches,
                "unexpected_transitions": unexpected,
                "mask_details": mask_details,
            }
        )

    overall_stage_accuracy = (
        float(np.mean([truth == predicted for truth, predicted in zip(all_stage_true, all_stage_predicted)]))
        if all_stage_true
        else 0.0
    )
    transition_recall = (
        float(np.mean(all_transition_matches)) if all_transition_matches else 0.0
    )
    overall = {
        "stage_accuracy": round(overall_stage_accuracy, 6),
        "transition_match_rate": round(transition_recall, 6),
        "transition_tolerance_s": transition_tolerance_s,
        "mask_iou_mean": round(float(np.mean(all_ious)), 6) if all_ious else 0.0,
        "mask_iou_min": round(float(np.min(all_ious)), 6) if all_ious else 0.0,
        "area_ratio_mae": round(
            float(np.mean(all_area_errors)) if all_area_errors else 0.0, 6
        ),
        "mean_transition_time_error_s": round(
            float(np.mean(all_timing_errors)) if all_timing_errors else 0.0, 6
        ),
    }
    deterministic: dict[str, Any] = {"checked": False}
    if baseline_analysis is not None:
        baseline_data, _ = _load_json(baseline_analysis)
        deterministic = {
            "checked": True,
            "identical": _stable_signature(analysis_data)
            == _stable_signature(baseline_data),
        }
    passed = (
        overall["stage_accuracy"] >= 0.85
        and overall["transition_match_rate"] >= 0.75
        and overall["mask_iou_mean"] >= 0.50
        and overall["area_ratio_mae"] <= 0.06
    )
    return {
        "schema_version": "proofing-verification-v1",
        "passed": bool(passed),
        "overall": overall,
        "determinism": deterministic,
        "batches": batch_reports,
        "artifact_sha256_truth": truth_data.get("artifact_sha256"),
    }


def _timestamp_delta_seconds(first: str, second: str) -> float:
    from datetime import datetime

    return (
        datetime.fromisoformat(second.replace("Z", "+00:00"))
        - datetime.fromisoformat(first.replace("Z", "+00:00"))
    ).total_seconds()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
