from pathlib import Path

from .config import load_config
from .pipeline import analyze_sample
from .storage import persist_result
from .utils import read_json


def _set_metrics(truth_values, predicted_values):
    truth = set(truth_values)
    predicted = set(predicted_values)
    tp = len(truth & predicted)
    fp = len(predicted - truth)
    fn = len(truth - predicted)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "ground_truth": sorted(truth_values, key=repr),
        "predicted": sorted(predicted_values, key=repr),
    }


def _boundary_metrics(truth_boundaries, detected_boundaries, tolerance, fps):
    frames = sorted(
        {
            (abs(gt - detected), gt_index, detected_index)
            for gt_index, gt in enumerate(truth_boundaries)
            for detected_index, detected in enumerate(detected_boundaries)
            if abs(gt - detected) <= tolerance
        }
    )
    matched_gt = set()
    matched_detected = set()
    assignments = {}
    for _, gt_index, detected_index in frames:
        if gt_index in matched_gt or detected_index in matched_detected:
            continue
        matched_gt.add(gt_index)
        matched_detected.add(detected_index)
        assignments[gt_index] = detected_index
    details = []
    deviations = []
    deviations_sec = []
    for index, frame in enumerate(truth_boundaries):
        if index in assignments:
            detected = detected_boundaries[assignments[index]]
            deviation = abs(detected - frame)
            deviations.append(deviation)
            deviations_sec.append(deviation / fps)
            details.append(
                {
                    "ground_truth_frame": int(frame),
                    "detected_frame": int(detected),
                    "ground_truth_time_sec": round(frame / fps, 6),
                    "detected_time_sec": round(detected / fps, 6),
                    "deviation": int(deviation),
                    "deviation_sec": round(deviation / fps, 6),
                    "matched": True,
                }
            )
        else:
            details.append(
                {
                    "ground_truth_frame": int(frame),
                    "ground_truth_time_sec": round(frame / fps, 6),
                    "detected_frame": None,
                    "detected_time_sec": None,
                    "deviation": None,
                    "deviation_sec": None,
                    "matched": False,
                }
            )
    tp = len(matched_gt)
    fp = len(detected_boundaries) - len(matched_detected)
    fn = len(truth_boundaries) - tp
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 1.0
    return {
        "ground_truth_count": len(truth_boundaries),
        "detected_count": len(detected_boundaries),
        "matched_count": tp,
        "false_count": fp,
        "false_boundaries": [
            int(detected_boundaries[index])
            for index in range(len(detected_boundaries))
            if index not in matched_detected
        ],
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "mean_abs_deviation_frames": round(
            sum(deviations) / len(deviations) if deviations else 0.0, 6
        ),
        "max_abs_deviation_frames": round(float(max(deviations)) if deviations else 0.0, 6),
        "mean_abs_deviation_sec": round(
            sum(deviations_sec) / len(deviations_sec) if deviations_sec else 0.0, 6
        ),
        "max_abs_deviation_sec": round(
            float(max(deviations_sec)) if deviations_sec else 0.0, 6
        ),
        "details": details,
    }


def _stage_matches(truth_stages, detected_stages):
    matches = []
    for truth_stage in truth_stages:
        best_stage = None
        best_overlap = -1
        for stage in detected_stages:
            start = max(truth_stage["start_frame"], stage["start_frame"])
            end = min(truth_stage["end_frame"], stage["end_frame"])
            overlap = max(0, end - start + 1)
            if overlap > best_overlap:
                best_stage = stage
                best_overlap = overlap
        predicted_step = best_stage.get("aligned_step_no") if best_stage else None
        matches.append(
            {
                "stage_index": int(truth_stage["stage_index"]),
                "ground_truth_step": int(truth_stage["step_no"]),
                "predicted_step": int(predicted_step) if predicted_step is not None else None,
                "correct": predicted_step == truth_stage["step_no"],
            }
        )
    accuracy = (
        sum(1 for item in matches if item["correct"]) / len(matches) if matches else 1.0
    )
    return matches, round(accuracy, 6)


def _frame_alignment_accuracy(truth_stages, detected_stages, frame_count):
    correct = 0
    for frame_index in range(frame_count):
        truth_step = None
        predicted_step = None
        for stage in truth_stages:
            if stage["start_frame"] <= frame_index <= stage["end_frame"]:
                truth_step = stage["step_no"]
                break
        for stage in detected_stages:
            if stage["start_frame"] <= frame_index <= stage["end_frame"]:
                predicted_step = stage.get("aligned_step_no")
                break
        if truth_step is not None and predicted_step == truth_step:
            correct += 1
    return round(correct / frame_count if frame_count else 1.0, 6)


def _review_metrics(truth_occlusions, review_clips, frame_count):
    truth_frames = set()
    for interval in truth_occlusions:
        start = max(0, int(interval["start_frame"]))
        end = min(frame_count - 1, int(interval["end_frame"]))
        truth_frames.update(range(start, end + 1))
    review_frames = set()
    for clip in review_clips:
        review_frames.update(range(clip["start_frame"], clip["end_frame"] + 1))
    reviewed_truth = truth_frames & review_frames
    intervals_covered = sum(
        1
        for interval in truth_occlusions
        if any(
            clip["start_frame"] <= interval["end_frame"]
            and clip["end_frame"] >= interval["start_frame"]
            for clip in review_clips
        )
    )
    return {
        "clip_count": len(review_clips),
        "occlusion_frame_count": len(truth_frames),
        "occlusion_frames_reviewed": len(reviewed_truth),
        "occlusion_frame_coverage": round(
            len(reviewed_truth) / len(truth_frames) if truth_frames else 1.0, 6
        ),
        "occlusion_interval_coverage": round(
            intervals_covered / len(truth_occlusions) if truth_occlusions else 1.0, 6
        ),
        "review_frame_count": len(review_frames),
        "review_frames_outside_occlusion": len(review_frames - truth_frames),
    }


def evaluate_case(case_dir, config, template_path, tolerance, database_path=None):
    result = analyze_sample(case_dir, config=config, template_path=template_path)
    if database_path:
        persist_result(result, database_path)
    truth = read_json(Path(case_dir) / "truth.json")
    truth_stages = truth.get("stages", [])
    truth_boundaries = truth.get("boundaries")
    if truth_boundaries is None:
        truth_boundaries = truth.get("stage_boundaries")
    if truth_boundaries is None and truth_stages:
        truth_boundaries = [
            stage.get("start_frame")
            for stage in truth_stages[1:]
            if stage.get("start_frame") is not None
        ]
    if truth_boundaries is None:
        truth_boundaries = []
    truth_omissions = truth.get("omissions", truth.get("omitted_steps", []))
    truth_inversions = truth.get("inversions", truth.get("inversion_pairs", []))
    truth_rollbacks = truth.get("rollbacks", truth.get("rollback_pairs", []))
    for item in truth_stages:
        if "step_no" not in item:
            item["step_no"] = item.get("ground_truth_step", item.get("step"))
    normalised_rollbacks = []
    for item in truth_rollbacks:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            normalised_rollbacks.append({"from_step": item[0], "to_step": item[1]})
        else:
            normalised_rollbacks.append(item)
    truth_rollbacks = normalised_rollbacks
    detected_boundaries = [
        item["frame_index"] for item in result["segmentation"]["boundaries"] if item["frame_index"] != 0
    ]
    boundary = _boundary_metrics(
        truth_boundaries,
        detected_boundaries,
        tolerance,
        float(result["detection"]["fps"]),
    )
    stage_matches, stage_accuracy = _stage_matches(
        truth_stages, result["segmentation"]["stages"]
    )
    frame_accuracy = _frame_alignment_accuracy(
        truth_stages,
        result["segmentation"]["stages"],
        result["detection"]["frame_count"],
    )
    omissions = result["findings"]["omissions"]
    predicted_confirmed = [
        item["step_no"] for item in omissions if item["status"] == "omitted"
    ]
    predicted_uncertain = [
        item["step_no"] for item in omissions if item["status"] == "uncertain_missing"
    ]
    omission = _set_metrics(truth_omissions, predicted_confirmed)
    omission["predicted_confirmed"] = predicted_confirmed
    omission["predicted_uncertain"] = predicted_uncertain
    omission["confirmed_in_review_count"] = sum(
        1
        for item in omissions
        if item["status"] == "omitted" and item.get("in_review")
    )
    inversion = _set_metrics(
        [tuple(pair) for pair in truth_inversions],
        [
            tuple(item["position_pair"])
            for item in result["findings"]["inversions"]
        ],
    )
    rollback = _set_metrics(
        [
            (item["from_step"], item["to_step"])
            for item in truth_rollbacks
        ],
        [
            (item["from_step"], item["to_step"])
            for item in result["findings"]["rollbacks"]
        ],
    )
    review = _review_metrics(
        truth.get("occlusion_intervals", []),
        result["review_clips"],
        result["detection"]["frame_count"],
    )
    benchmark_config = config.get("benchmark", {})
    alignment_threshold = float(
        benchmark_config.get("min_stage_alignment_accuracy", 0.90)
    )
    coverage_threshold = float(
        benchmark_config.get("min_occlusion_frame_coverage", 0.90)
    )
    occlusion_case = bool(truth.get("occlusion_intervals"))
    passed = {
        "boundaries": boundary["f1"] >= 0.999
        and boundary["mean_abs_deviation_frames"] <= tolerance,
        "alignment": stage_accuracy >= alignment_threshold,
        "omissions": omission["f1"] >= 0.999,
        "inversions": inversion["f1"] >= 0.999,
        "rollbacks": rollback["f1"] >= 0.999,
        "occlusion_review": (
            not occlusion_case
            or (
                review["occlusion_frame_coverage"] >= coverage_threshold
                and review["occlusion_interval_coverage"] >= coverage_threshold
                and review["review_frames_outside_occlusion"] == 0
            )
        ),
    }
    return {
        "case_id": result["case_id"],
        "run_id": result["run_id"],
        "frame_count": result["detection"]["frame_count"],
        "detected_stage_count": len(result["segmentation"]["stages"]),
        "phase_count": len(result["segmentation"]["stages"]),
        "boundary_tolerance_frames": tolerance,
        "boundary": boundary,
        "stage_alignment_accuracy": stage_accuracy,
        "frame_alignment_accuracy": frame_accuracy,
        "stage_matches": stage_matches,
        "omission": omission,
        "inversion": inversion,
        "rollback": rollback,
        "review": review,
        "passed": passed,
        "all_passed": all(passed.values()),
    }


def _aggregate_case_metrics(cases, key):
    tp = sum(case[key]["tp"] for case in cases)
    fp = sum(case[key]["fp"] for case in cases)
    fn = sum(case[key]["fn"] for case in cases)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
    }


def benchmark_samples(
    samples_dir,
    config=None,
    config_path=None,
    template_path=None,
    database_path=None,
    tolerance=None,
):
    config = config or load_config(config_path)
    samples_dir = Path(samples_dir).resolve()
    benchmark_config = config.get("benchmark", {})
    tolerance = int(
        benchmark_config.get("boundary_tolerance_frames", 3)
        if tolerance is None
        else tolerance
    )
    case_dirs = [
        path
        for path in sorted(samples_dir.iterdir())
        if path.is_dir() and (path / "truth.json").exists() and (path / "manifest.json").exists()
    ]
    cases = [
        evaluate_case(path, config, template_path, tolerance, database_path)
        for path in case_dirs
    ]
    case_count = len(cases)
    summary = {
        "case_count": case_count,
        "all_passed": all(case["all_passed"] for case in cases),
        "case_pass_rate": round(
            sum(1 for case in cases if case["all_passed"]) / case_count
            if case_count
            else 1.0,
            6,
        ),
        "mean_boundary_f1": round(
            sum(case["boundary"]["f1"] for case in cases) / case_count if case_count else 1.0,
            6,
        ),
        "mean_boundary_abs_deviation_frames": round(
            sum(case["boundary"]["mean_abs_deviation_frames"] for case in cases)
            / case_count
            if case_count
            else 0.0,
            6,
        ),
        "mean_stage_alignment_accuracy": round(
            sum(case["stage_alignment_accuracy"] for case in cases) / case_count
            if case_count
            else 1.0,
            6,
        ),
        "mean_frame_alignment_accuracy": round(
            sum(case["frame_alignment_accuracy"] for case in cases) / case_count
            if case_count
            else 1.0,
            6,
        ),
        "mean_occlusion_frame_coverage": round(
            sum(case["review"]["occlusion_frame_coverage"] for case in cases) / case_count
            if case_count
            else 1.0,
            6,
        ),
        "omission": _aggregate_case_metrics(cases, "omission"),
        "inversion": _aggregate_case_metrics(cases, "inversion"),
        "rollback": _aggregate_case_metrics(cases, "rollback"),
    }
    return {
        "template_id": "WST-BOLT-INSPECT-v1",
        "template_valid": True,
        "samples_root": str(samples_dir),
        "config": {
            "algorithm_version": config.get("algorithm_version", "gsb-1.0.0"),
            "boundary_tolerance_frames": tolerance,
            "benchmark": benchmark_config,
        },
        "cases": cases,
        "summary": summary,
    }
